#!/usr/bin/env python3
"""Measures the search with finished work: does the ranking find the files that a commit went on to change?

    bench.py <git folder> <cases.json> <work folder> [all|tune|check] ['{"path": 1}' ...]

cases.json: [{"commit": "abc123", "task": "the text of the ticket"}]. The index is made from the code before the commit.
"""
import json, os, subprocess, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ['RAG_HOME'] = str(Path(sys.argv[3]) / 'index') if len(sys.argv) > 3 else tempfile.mkdtemp()  # Never the real index
import rag

DEFAULTS = dict(rag.W)


def git(folder, *args):
    return subprocess.run(['git', '-C', folder, *args], capture_output=True, check=True).stdout


def measure(job):
    repo, case, work, settings = job
    folder = Path(work) / case['commit']
    if not (folder / 'rag.json').exists():  # HEAD is the commit before, so the history knows nothing of the work itself
        folder.mkdir(parents=True, exist_ok=True)
        git(folder, 'clone', '-q', '--shared', '--no-checkout', repo, 'code')
        git(folder / 'code', 'checkout', '-q', '--detach', case['commit'] + '^')
        (folder / 'rag.json').write_text(json.dumps({'sources': [{'name': 'app', 'path': 'code', 'skip': ['.scratch']}]}))
    project = rag.Project(folder / 'rag.json')
    if not project.database.exists():
        rag.index(project)
    index = rag.Index(project)
    changed = git(repo, 'diff', '--name-only', '--diff-filter=M', case['commit'] + '^', case['commit']).decode().split()
    changed = [p for p in changed if rag.kind_of(p) == 'code' and (folder / 'code' / p).is_file()]
    results = []
    for values in settings:
        rag.W.update({**DEFAULTS, **values})
        ranked = [p for _, p in index.rank_files(case['task'])]
        results.append([len([p for p in changed if p in ranked[:n]]) / max(len(changed), 1) for n in (10, 25, 40)])
    return case, changed, ranked, results


if __name__ == '__main__':
    repo, cases, work = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), sys.argv[3]
    part = sys.argv[4] if len(sys.argv) > 4 else 'all'  # tune: every second case; check: the others
    cases = {'all': cases, 'tune': cases[::2], 'check': cases[1::2]}[part]
    settings = [json.loads(a) for a in sys.argv[5:]] or [{}]
    with ProcessPoolExecutor(4) as pool:
        done = [r for r in pool.map(measure, [(repo, c, work, settings) for c in cases]) if r[1]]
    if len(settings) == 1:
        for case, changed, ranked, results in done:
            missed = [p.split('/')[-1] for p in changed if p not in ranked[:25]]
            print(f'{case.get("name", case["commit"]):8} {len(changed) - len(missed):2} of {len(changed):2}  missed: {", ".join(missed)[:110]}')
    for i, values in enumerate(settings):
        print('found in the first 10 / 25 / 40:', ' / '.join(f'{sum(r[3][i][n] for r in done) / len(done):.0%}' for n in range(3)), values or '')
