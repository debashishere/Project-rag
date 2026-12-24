#!/usr/bin/env python3
"""Measures the search with finished work: does the ranking find the files that a commit went on to change?

    bench.py <git folder> <cases.json> <work folder> [all|tune|check] ['{"path": 1}' ...]

cases.json: [{"commit": "abc123", "task": "the text of the ticket"}]. The index is made from the code before the commit.
With BENCH_VECTORS='{"server": ..., "model": ...}' (as "vectors" in rag.json) it also measures search by meaning, also with
the settings "vectors": 0 and "piece": 0. All cases share one file with vectors, because they share most pieces.
"""
import json, os, sqlite3, subprocess, sys, tempfile, time
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ['RAG_HOME'] = str(Path(sys.argv[3]) / 'index') if len(sys.argv) > 3 else tempfile.mkdtemp()  # Never the real index
import rag

DEFAULTS = dict(rag.W)
VECTORS = json.loads(os.environ.get('BENCH_VECTORS', 'null'))


def git(folder, *args):
    return subprocess.run(['git', '-C', folder, *args], capture_output=True, check=True).stdout


def shared(work):
    """The file with the vectors of all cases for this model."""
    return Path(work) / f'{Path(VECTORS["model"]).name}.sqlite'


def prepare(job):
    repo, case, work, _ = job
    folder = Path(work) / case['commit']
    if not (folder / 'rag.json').exists():  # HEAD is the commit before, so the history knows nothing of the work itself
        folder.mkdir(parents=True, exist_ok=True)
        git(folder, 'clone', '-q', '--shared', '--no-checkout', repo, 'code')
        git(folder / 'code', 'checkout', '-q', '--detach', case['commit'] + '^')
        (folder / 'rag.json').write_text(json.dumps({'sources': [{'name': 'app', 'path': 'code', 'skip': ['.scratch']}]}))
    project = rag.Project(folder / 'rag.json')
    if not project.database.exists():
        rag.index(project)
    return project


def embed(projects, cases, work):
    """Makes the vectors that are missing, for the pieces and for the tasks."""
    db, missing = sqlite3.connect(shared(work)), {}
    db.executescript('CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB); CREATE TABLE IF NOT EXISTS tasks (task TEXT PRIMARY KEY, vector BLOB)')
    known = {key for key, in db.execute('SELECT key FROM vectors')}
    for project in projects:
        project.vectors = VECTORS
        missing.update((k, t) for k, t in rag.vector_texts(rag.connect(project), VECTORS).values() if k not in known)
    begin = time.monotonic()
    if missing:
        rag.add_vectors(db, projects[0], missing, 7200)
        print(f'{len(missing)} new vectors in {time.monotonic() - begin:.0f} seconds')
    with rag.Model(projects[0], 600) as model, db:
        for case in cases:
            text = VECTORS.get('query', '') + case['task']
            if not db.execute('SELECT 1 FROM tasks WHERE task = ?', (text,)).fetchone():
                db.execute('INSERT INTO tasks VALUES (?, ?)', (text, model.embed([text[:rag.MAX_TEXT]])[0].tobytes()))


def measure(job):
    repo, case, work, settings = job
    project, folder = prepare(job), Path(work) / case['commit']
    project.vectors = VECTORS
    index = rag.Index(project)
    if VECTORS:
        index.db.execute('ATTACH ? AS shared', (str(shared(work)),))
        index.db.execute('DROP TABLE IF EXISTS main.vectors')  # So that the name means the shared one
        index.asked[case['task']] = array('f', index.db.execute('SELECT vector FROM tasks WHERE task = ?', (VECTORS.get('query', '') + case['task'],)).fetchone()[0])
    changed = git(repo, 'diff', '--name-only', '--diff-filter=M', case['commit'] + '^', case['commit']).decode().split()
    changed = [p for p in changed if rag.kind_of(p) == 'code' and (folder / 'code' / p).is_file()]
    results = []
    for values in settings:
        rag.W.update({**DEFAULTS, **values})
        ranked = [p for _, p in index.rank_files(case['task'])]
        pieces = [h['path'] for h in index.search(case['task'], ['code'], limit=25, per_file=1)]
        shown = rag.pack(index, case['task'], 12000)[0].partition('## Code\n')[2]
        packed = [p for p in changed if f'/{p}:' in shown]
        results.append([len([p for p in changed if p in found]) / max(len(changed), 1) for found in (ranked[:10], ranked[:25], ranked[:40], pieces[:10], pieces, packed)])
    return case, changed, ranked, results


if __name__ == '__main__':
    repo, cases, work = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), sys.argv[3]
    part = sys.argv[4] if len(sys.argv) > 4 else 'all'  # tune: every second case; check: the others
    cases = {'all': cases, 'tune': cases[::2], 'check': cases[1::2]}[part]
    settings = [json.loads(a) for a in sys.argv[5:]] or [{}]
    jobs = [(repo, c, work, settings) for c in cases]
    with ProcessPoolExecutor(4) as pool:
        projects = list(pool.map(prepare, jobs))
        if VECTORS:
            embed(projects, cases, work)
        done = [r for r in pool.map(measure, jobs) if r[1]]
    if len(settings) == 1:
        for case, changed, ranked, results in done:
            missed = [p.split('/')[-1] for p in changed if p not in ranked[:25]]
            print(f'{case.get("name", case["commit"]):8} {len(changed) - len(missed):2} of {len(changed):2}  missed: {", ".join(missed)[:110]}')
    print('found in: first 10 / 25 / 40 files | first 10 / 25 of search | code in a pack of 12000')
    for i, values in enumerate(settings):
        mean = [f'{sum(r[3][i][n] for r in done) / len(done):4.0%}' for n in range(6)]
        print(' /'.join(mean[:3]), '|', ' /'.join(mean[3:5]), '|', mean[5], ' ', values or '')
        if i:  # Against the first setting, case by case
            print('    better, worse, equal:', '  '.join(','.join(str(sum(test(r[3][i][n], r[3][0][n]) for r in done)) for test in (float.__gt__, float.__lt__, float.__eq__)) for n in range(6)))
