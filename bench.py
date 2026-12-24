#!/usr/bin/env python3
"""Measures the search with finished work: does the ranking find the files that a commit went on to change?

    bench.py [--budget N] <git folder> <cases.json> <work folder> [all|tune|check] ['{"path": 1}' ...]

cases.json: [{"commit": "abc123", "task": "the text of the ticket", "base": "optional first commit"}].
The index is made from the code before the base commit (or before the commit when base is omitted).
With BENCH_BUDGET=N (or --budget N) it packs to N tokens (default 8000).
With BENCH_VECTORS='{"server": ..., "model": ...}' (as "vectors" in rag.json) it also measures search by meaning, also with
the settings "vectors": 0 and "piece": 0. All cases share one file with vectors, because they share most pieces.
"""
import argparse, json, os, re, sqlite3, subprocess, sys, tempfile, time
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


def prepare(job):
    repo, case, work, *_ = job
    folder = case_folder(work, case)
    if not (folder / 'rag.json').exists():  # HEAD is the commit before, so the history knows nothing of the work itself
        folder.mkdir(parents=True, exist_ok=True)
        git(folder, 'clone', '-q', '--shared', '--no-checkout', repo, 'code')
        git(folder / 'code', 'checkout', '-q', '--detach', case_base(case))
        (folder / 'rag.json').write_text(json.dumps({'sources': [{'name': 'app', 'path': 'code', 'skip': ['.scratch']}]}))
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


def pack_sections(pack_text, code_root):
    """Extract listed and code-included relative paths from a rag.pack output."""
    prefix = f'{code_root}/'
    file_section = pack_text.partition('## Code files that fit best, best first\n')[2].partition('\n## ')[0]
    listed = [line[2 + len(prefix):] for line in file_section.splitlines() if line.startswith(f'- {prefix}')]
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


def _measure(job):
    repo, case, work, settings, *rest = job
    budget = rest[0] if rest else default_budget()
    project = prepare((repo, case, work, settings))
    project.vectors = VECTORS
    code_root = project.folder(project.sources[0])
    with rag.Index(project) as index:
        if VECTORS:
            index.use_shared_vectors(shared(work), case['task'])
        changed = git(repo, 'diff', '--name-only', '--diff-filter=AM', case_base(case), case['commit']).decode().splitlines()
        changed = [p for p in changed if p and rag.kind_of(p) == 'code']
        results, ranked, listed, packed = [], [], (), ()
        for values in settings:
            rag.W.update({**DEFAULTS, **values})
            ranked = [p for _, p in index.rank_files(case['task'])]
            pieces = [h['path'] for h in index.search(case['task'], ['code'], limit=25, per_file=1)]
            pack_text = rag.pack(index, case['task'], budget)[0]
            listed, packed = pack_sections(pack_text, code_root)
            results.append([len([p for p in changed if p in found]) / max(len(changed), 1) for found in (ranked[:10], ranked[:25], ranked[:40], pieces[:10], pieces, listed, packed)])
    return case, changed, ranked, results, listed, packed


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
    args = parser.parse_intermixed_args(argv)
    try:
        args.budget = default_budget() if args.budget is None else args.budget
    except ValueError as err:
        parser.error(str(err))
    if args.budget <= 0:
        parser.error(f'--budget must be positive, got {args.budget}')
    return args


def main(argv=None):
    args = parse_args(argv)
    os.environ['RAG_HOME'] = str(Path(args.work) / 'index')
    cases = json.loads(Path(args.cases).read_text())
    cases = {'all': cases, 'tune': cases[::2], 'check': cases[1::2]}[args.part]
    settings = [json.loads(a) for a in args.settings] or [{}]
    jobs = [(args.repo, c, args.work, settings, args.budget) for c in cases]
    with ProcessPoolExecutor(4) as pool:
        projects = list(pool.map(prepare, jobs))
        if VECTORS:
            embed(projects, cases, args.work)
        done = [r for r in pool.map(_measure, jobs) if r[1]]
    if len(settings) == 1:
        for case, changed, ranked, results, listed, packed in done:
            packed_set = set(packed)
            ranked_set = set(ranked[:40]) | set(listed)
            in_pack = [p for p in changed if p in packed_set]
            cutoff = [p.split('/')[-1] for p in changed if p not in packed_set and p in ranked_set]
            missed = [p.split('/')[-1] for p in changed if p not in packed_set and p not in ranked_set]
            in_ranked = len(changed) - len(missed)
            line = f'{case.get("name", case["commit"]):8} {len(in_pack):2} of {len(changed):2} packed ({in_ranked:2} ranked)'
            if cutoff:
                line += f'  budget cutoff: {", ".join(cutoff)[:110]}'
            if missed:
                line += f'  missed: {", ".join(missed)[:110]}'
            print(line)
    print(f'found in: first 10 / 25 / 40 files | first 10 / 25 of search | pack of {args.budget}: file list / code')
    for i, values in enumerate(settings):
        mean = [f'{sum(r[3][i][n] for r in done) / max(len(done), 1):4.0%}' for n in range(7)]
        print(' /'.join(mean[:3]), '|', ' /'.join(mean[3:5]), '|', ' /'.join(mean[5:7]), ' ', values or '')
        if i:  # Against the first setting, case by case
            print('    better, worse, equal:', '  '.join(','.join(str(sum(test(r[3][i][n], r[3][0][n]) for r in done)) for test in (float.__gt__, float.__lt__, float.__eq__)) for n in range(7)))


if __name__ == '__main__':
    main()
