#!/usr/bin/env python3
"""Measures the search with finished work: does the ranking find the files that a commit went on to change?

    bench.py [--budget N] [--config PATH] <git folder> <cases.json> <work folder> [all|tune|check] ['{"path": 1}' ...]

cases.json: [{"commit": "abc123", "task": "the text of the ticket", "base": "optional first commit"}].
The index is made from the code before the base commit (or before the commit when base is omitted).
With BENCH_BUDGET=N (or --budget N) it packs to N tokens (default 8000).
With BENCH_RAG_CONFIG=PATH (or --config PATH) it mirrors a rag.json multi-source template inside each checkout.
With BENCH_VECTORS='{"server": ..., "model": ...}' (as "vectors" in rag.json) it also measures search by meaning, also with
the settings "vectors": 0 and "piece": 0. All cases share one file with vectors, because they share most pieces.
"""
import argparse, fnmatch, json, os, re, sqlite3, subprocess, sys, tempfile, time
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

if 'RAG_HOME' not in os.environ:
    os.environ['RAG_HOME'] = tempfile.mkdtemp()  # Never the real index
import rag

DEFAULTS = dict(rag.W)
DEFAULT_BUDGET = 8000
VECTORS = json.loads(os.environ.get('BENCH_VECTORS', 'null'))


def default_budget():
    value = int(os.environ.get('BENCH_BUDGET', DEFAULT_BUDGET))
    if value <= 0:
        raise ValueError(f'BENCH_BUDGET must be positive, got {value}')
    return value


def default_config():
    return os.environ.get('BENCH_RAG_CONFIG') or None


def load_config(config_path):
    """Load and validate a rag.json template file."""
    path = Path(config_path).expanduser().resolve()
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        raise rag.Problem(f'No config template at {path}')
    except ValueError as err:
        raise rag.Problem(f'{path} is not valid JSON: {err}')
    sources = data.get('sources')
    if not sources or not all(isinstance(s, dict) and s.get('path') and s.get('name') for s in sources):
        raise rag.Problem(f'{path}: "sources" needs at least one entry with "name" and "path"')
    names = [s['name'] for s in sources]
    if len(set(names)) != len(names):
        raise rag.Problem(f'{path}: two sources have the same name')
    return path, data


def git(folder, *args):
    return subprocess.run(['git', '-C', folder, *args], capture_output=True, check=True).stdout


def shared(work):
    """The file with the vectors of all cases for this model."""
    return Path(work) / f'{Path(VECTORS["model"]).name}.sqlite'


def case_base(case):
    """Git ref for the pre-ticket state: before the base commit, or the target commit's parent."""
    return f"{case.get('base') or case['commit']}^"


def case_folder(work, case):
    key = f"{case['base']}-{case['commit']}" if case.get('base') else case['commit']
    return Path(work) / key.replace('/', '_')


DEFAULT_SOURCES = [{'name': 'app', 'path': 'code', 'skip': ['.scratch']}]


def _resolve_source_rel(raw, template_dir, repo_root):
    """Map a template source path to a relative path inside the repository, or None if external."""
    build_root = Path(f'{repo_root}-build')
    resolved = raw.resolve() if raw.is_absolute() else (template_dir / raw).resolve()
    for root in (repo_root, build_root):
        if resolved == root or root in resolved.parents:
            return resolved.relative_to(root)
    if not raw.is_absolute() and not (template_dir == repo_root or repo_root in template_dir.parents):
        candidate = (repo_root / raw).resolve()
        if candidate == repo_root or repo_root in candidate.parents:
            return candidate.relative_to(repo_root)
    return None


def _matches_patterns(path, patterns):
    return any(fnmatch.fnmatch(path, p) or path.startswith(p.rstrip('/') + '/') for p in patterns)


def _source_has_files(folder, include, skip):
    for base, dirs, names in os.walk(folder):
        here = Path(base).relative_to(folder)
        dirs[:] = sorted(d for d in dirs if d not in rag.SKIP_DIRS and not _matches_patterns(str(here / d), skip))
        for name in sorted(names):
            path = str(here / name)
            full = Path(base) / name
            if full.suffix.lower() not in rag.CODE | rag.TEXT or full.is_symlink():
                continue
            if any(fnmatch.fnmatch(name.lower(), p) for p in rag.PRIVATE) or _matches_patterns(path, skip) or not _matches_patterns(path, include):
                continue
            return True
    return False


def _build_case_config(repo, checkout, config_path):
    if not config_path:
        return {'sources': [dict(s) for s in DEFAULT_SOURCES]}
    cfg_file, data = load_config(config_path)
    repo_root = Path(repo).resolve()
    template_dir = cfg_file.parent
    template_skip = list(data.get('skip', []))
    sources = []
    for source in data['sources']:
        rel = _resolve_source_rel(Path(source['path']).expanduser(), template_dir, repo_root)
        target = checkout / rel if rel is not None else None
        if target is None or not target.is_dir():
            continue
        if 'include' in source and not _source_has_files(target, source['include'], template_skip + source.get('skip', [])):
            continue
        entry = dict(source)
        entry['path'] = 'code' if rel == Path('.') else (Path('code') / rel).as_posix()
        sources.append(entry)
    result = {'sources': sources or [dict(s) for s in DEFAULT_SOURCES]}
    if data.get('name'):
        result['name'] = data['name']
    if template_skip:
        result['skip'] = template_skip
    return result


def prepare(job):
    repo, case, work, *_ = job
    config_path = job[5] if len(job) > 5 else default_config()
    folder = case_folder(work, case)
    if not (folder / 'rag.json').exists():  # HEAD is the commit before, so the history knows nothing of the work itself
        folder.mkdir(parents=True, exist_ok=True)
        git(folder, 'clone', '-q', '--shared', '--no-checkout', repo, 'code')
        git(folder / 'code', 'checkout', '-q', '--detach', case_base(case))
        (folder / 'rag.json').write_text(json.dumps(_build_case_config(repo, folder / 'code', config_path)))
    project = rag.Project(folder / 'rag.json')
    if not project.database.exists():
        rag.index(project)
    return project


def embed(projects, cases, work):
    """Makes the vectors that are missing, for the pieces and for the tasks."""
    db, missing = sqlite3.connect(shared(work)), {}
    try:
        rag.ensure_vectors_table(db)
        db.execute('CREATE TABLE IF NOT EXISTS tasks (task TEXT PRIMARY KEY, vector BLOB)')
        known = {key for key, in db.execute('SELECT key FROM vectors')}
        for project in projects:
            project.vectors = VECTORS
            with rag.Index(project) as idx:
                missing.update((k, t) for k, t in rag.vector_texts(idx.db, VECTORS).values() if k not in known)
        begin = time.monotonic()
        if missing:
            rag.add_vectors(db, projects[0], missing, 7200)
            print(f'{len(missing)} new vectors in {time.monotonic() - begin:.0f} seconds')
        known_tasks = {t for t, in db.execute('SELECT task FROM tasks')}
        with rag.Model(projects[0], 600) as model, db:
            for case in cases:
                text = rag.query_text(VECTORS, case['task'])
                if text not in known_tasks:
                    db.execute('INSERT INTO tasks VALUES (?, ?)', (text, model.embed([text])[0].tobytes()))
                    known_tasks.add(text)
    finally:
        db.close()


def _list_section(pack_text, heading, prefix):
    section = pack_text.partition(f'{heading}\n')[2].partition('\n## ')[0]
    return [line[2 + len(prefix):] for line in section.splitlines() if line.startswith(f'- {prefix}')]


def pack_sections(pack_text, code_root):
    """Extract listed and code-included relative paths from a rag.pack output."""
    prefix = f'{code_root}/'
    listed = _list_section(pack_text, '## Code files that fit best, best first', prefix)
    code_section = pack_text.partition('## Code\n')[2]
    packed = []
    in_fence = False
    for line in code_section.splitlines():
        if line.startswith('```'):
            in_fence = not in_fence
        elif not in_fence and line.startswith(f'### {prefix}'):
            rest = line[4 + len(prefix):]
            packed.append(re.sub(r':\d+-\d+(?: \(.*\))?$', '', rest))
    return listed, packed


def pack_support_sections(pack_text, code_root):
    """Extract nearby test paths and packed document paths from a rag.pack output."""
    prefix = f'{code_root}/'
    nearby_tests = _list_section(pack_text, '## Tests nearby', prefix)
    doc_section = pack_text.partition('## Documents and notes\n')[2].partition('\n## Code\n')[0]
    packed_docs = []
    for line in doc_section.splitlines():
        if line.startswith(f'### {prefix}'):
            rest = line[4 + len(prefix):]
            stripped = re.sub(r':\d+-\d+(?: \(.*\))?$', '', rest)
            if stripped != rest:
                packed_docs.append(stripped)
    return nearby_tests, list(dict.fromkeys(packed_docs))


def _recall(targets, found):
    if not targets:
        return 0.0
    found_set = set(found)
    return sum(1 for p in targets if p in found_set) / len(targets)


def _changed_by_kind(repo, case):
    diff_paths = git(repo, 'diff', '--name-only', '--diff-filter=AM', case_base(case), case['commit']).decode().splitlines()
    by_kind = {'code': [], 'test': [], 'doc': []}
    for path in diff_paths:
        if path and Path(path).suffix.lower() in rag.CODE | rag.TEXT:
            by_kind[rag.kind_of(path)].append(path)
    return by_kind


def measure_case(job):
    """Measure code, test, and documentation recall for one ticket case."""
    repo, case, work, settings, *rest = job
    budget = rest[0] if rest and rest[0] is not None else default_budget()
    config_path = rest[1] if len(rest) > 1 else default_config()
    project = prepare((repo, case, work, settings, budget, config_path))
    project.vectors = VECTORS
    checkout_root = (case_folder(work, case) / 'code').resolve()
    source_prefixes = {}
    for source in project.sources:
        rel = project.folder(source).relative_to(checkout_root)
        source_prefixes[source['name']] = '' if rel == Path('.') else rel.as_posix() + '/'

    def to_repo_path(source, path):
        return source_prefixes[source] + path

    with rag.Index(project) as index:
        if VECTORS:
            index.use_shared_vectors(shared(work), case['task'])
        changed_by_kind = _changed_by_kind(repo, case)
        changed_code = changed_by_kind['code']
        changed_tests = changed_by_kind['test']
        changed_docs = changed_by_kind['doc']
        results, test_results, doc_results = [], ([] if changed_tests else None), ([] if changed_docs else None)
        ranked, listed, packed = [], (), ()
        ranked_tests, nearby_tests, searched_docs, packed_docs = [], (), (), ()
        for values in settings:
            rag.W.update({**DEFAULTS, **values})
            ranked = list(dict.fromkeys(to_repo_path(s, p) for s, p in index.rank_files(case['task'])))
            pieces = list(dict.fromkeys(to_repo_path(h['source'], h['path']) for h in index.search(case['task'], ['code'], limit=25, per_file=1)))
            ranked_tests = list(dict.fromkeys(to_repo_path(s, p) for s, p in index.rank_files(case['task'], 'test')))
            searched_docs = list(dict.fromkeys(to_repo_path(h['source'], h['path']) for h in index.search(case['task'], ['doc'], limit=25, per_file=1)))
            pack_text = rag.pack(index, case['task'], budget)[0]
            listed, packed = pack_sections(pack_text, checkout_root)
            nearby_tests, packed_docs = pack_support_sections(pack_text, checkout_root)
            results.append([_recall(changed_code, found) for found in (ranked[:10], ranked[:25], ranked[:40], pieces[:10], pieces, listed, packed)])
            if test_results is not None:
                test_results.append([_recall(changed_tests, found) for found in (ranked_tests[:8], ranked_tests[:25], nearby_tests)])
            if doc_results is not None:
                doc_results.append([_recall(changed_docs, found) for found in (searched_docs[:10], searched_docs, packed_docs)])
    return {
        'case': case,
        'changed': changed_by_kind,
        'ranked': ranked,
        'ranked_tests': ranked_tests,
        'results': results,
        'test_results': test_results,
        'doc_results': doc_results,
        'listed': listed,
        'packed': packed,
        'nearby_tests': nearby_tests,
        'searched_docs': searched_docs,
        'packed_docs': packed_docs,
    }


def _measure(job):
    r = measure_case(job)
    return r['case'], r['changed']['code'], r['ranked'], r['results'], r['listed'], r['packed']


def measure(job):
    return _measure(job)[:4]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Measures the search with finished work.')
    parser.add_argument('repo', help='git folder')
    parser.add_argument('cases', help='cases.json path')
    parser.add_argument('work', help='work folder')
    parser.add_argument('part', nargs='?', default='all', choices=['all', 'tune', 'check'])
    parser.add_argument('settings', nargs='*', help='JSON weight overrides')
    parser.add_argument('--budget', type=int, default=None, help=f'pack token budget (default: BENCH_BUDGET or {DEFAULT_BUDGET})')
    parser.add_argument('--config', default=None, help='optional rag.json template (default: BENCH_RAG_CONFIG)')
    args = parser.parse_intermixed_args(argv)
    try:
        args.budget = default_budget() if args.budget is None else args.budget
    except ValueError as err:
        parser.error(str(err))
    if args.budget <= 0:
        parser.error(f'--budget must be positive, got {args.budget}')
    args.config = default_config() if args.config is None else args.config
    if args.config:
        try:
            load_config(args.config)
        except (OSError, ValueError, rag.Problem) as err:
            parser.error(str(err))
    return args


def _format_case_line(label, targets, packed, cutoff_pool, ranked_pool, pack_word, rank_word):
    packed_set = set(packed)
    ranked_set = set(ranked_pool) | packed_set
    cutoff_set = set(cutoff_pool)
    in_pack = [p for p in targets if p in packed_set]
    cutoff = [p.split('/')[-1] for p in targets if p not in packed_set and p in cutoff_set]
    missed = [p.split('/')[-1] for p in targets if p not in packed_set and p not in ranked_set]
    in_ranked = len(targets) - len(missed)
    line = f'{label} {len(in_pack):2} of {len(targets):2} {pack_word} ({in_ranked:2} {rank_word})'
    if cutoff:
        line += f'  budget cutoff: {", ".join(cutoff)[:110]}'
    if missed:
        line += f'  missed: {", ".join(missed)[:110]}'
    return line


def _print_summary(header, cases, key, groups, settings):
    print(header)
    total = max(len(cases), 1)
    cols = sum(groups)
    for i, values in enumerate(settings):
        mean = [f'{sum(r[key][i][n] for r in cases) / total:4.0%}' for n in range(cols)]
        parts, offset = [], 0
        for size in groups:
            parts.append(' /'.join(mean[offset:offset + size]))
            offset += size
        print(' | '.join(parts), ' ', values or '')
        if i:  # Against the first setting, case by case
            print('    better, worse, equal:', '  '.join(','.join(str(sum(test(r[key][i][n], r[key][0][n]) for r in cases)) for test in (float.__gt__, float.__lt__, float.__eq__)) for n in range(cols)))


def main(argv=None):
    args = parse_args(argv)
    os.environ['RAG_HOME'] = str(Path(args.work) / 'index')
    cases = json.loads(Path(args.cases).read_text())
    cases = {'all': cases, 'tune': cases[::2], 'check': cases[1::2]}[args.part]
    settings = [json.loads(a) for a in args.settings] or [{}]
    jobs = [(args.repo, c, args.work, settings, args.budget, args.config) for c in cases]
    with ProcessPoolExecutor(4) as pool:
        projects = list(pool.map(prepare, jobs))
        if VECTORS:
            embed(projects, cases, args.work)
        done = [r for r in pool.map(measure_case, jobs) if any(r['changed'].values())]
    code_cases = [r for r in done if r['changed']['code']]
    test_cases = [r for r in done if r['changed']['test']]
    doc_cases = [r for r in done if r['changed']['doc']]
    if len(settings) == 1:
        for r in done:
            name = r['case'].get('name', r['case']['commit'])
            if r['changed']['code']:
                ranked_set = set(r['ranked'][:40]) | set(r['listed'])
                print(_format_case_line(f'{name:8}', r['changed']['code'], r['packed'], ranked_set, ranked_set, 'packed', 'ranked'))
            else:
                print(f'{name:8}  0 of  0 packed ( 0 ranked)')
            if r['changed']['test']:
                print(_format_case_line(f'{"":8} tests:', r['changed']['test'], r['nearby_tests'], r['ranked_tests'][:8], r['ranked_tests'][:25], 'nearby', 'ranked'))
            if r['changed']['doc']:
                print(_format_case_line(f'{"":8} docs: ', r['changed']['doc'], r['packed_docs'], r['searched_docs'], r['searched_docs'], 'packed', 'searched'))
    if code_cases or (not test_cases and not doc_cases):
        _print_summary(
            f'found in: first 10 / 25 / 40 files | first 10 / 25 of search | pack of {args.budget}: file list / code',
            code_cases, 'results', (3, 2, 2), settings,
        )
    if test_cases:
        _print_summary(
            f'tests found in ({len(test_cases)} cases): first 8 / 25 test files | pack of {args.budget}: Tests nearby',
            test_cases, 'test_results', (2, 1), settings,
        )
    if doc_cases:
        _print_summary(
            f'docs found in ({len(doc_cases)} cases): first 10 / 25 of search | pack of {args.budget}: Documents and notes',
            doc_cases, 'doc_results', (2, 1), settings,
        )


if __name__ == '__main__':
    main()
