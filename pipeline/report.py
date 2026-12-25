"""Reads the test reports from GitHub. Prints the first failures and writes all of them to the log."""
import glob, json, re, sys
from xml.etree import ElementTree

folder, log = sys.argv[1:]
failures = []
for path in glob.glob(folder + '/**/*.json', recursive=True):  # Jest and Vitest
    try:
        for suite in json.load(open(path))['testResults']:
            name = re.sub(r'^/home/runner/work/[^/]+/[^/]+/', '', suite['name'])
            failed = [t for t in suite['assertionResults'] if t['status'] == 'failed']
            if not failed and suite['status'] == 'failed':  # The file itself did not run
                failures.append((name, 'the file did not run', suite.get('message') or ''))
            failures += [(name, t['fullName'], '\n'.join(t.get('failureMessages') or [])) for t in failed]
    except (ValueError, KeyError, TypeError):
        continue  # Another kind of file
for path in glob.glob(folder + '/**/*.xml', recursive=True):  # JUnit, which pytest and most others can write
    try:
        cases = list(ElementTree.parse(path).iter('testcase'))
    except ElementTree.ParseError:
        continue
    for case in cases:
        for bad in case.findall('failure') + case.findall('error'):
            failures.append((case.get('file') or case.get('classname') or '', case.get('name') or '', (bad.get('message') or '') + '\n' + (bad.text or '')))

plain = lambda text: re.sub(r'\x1b\[[0-9;]*m', '', text)
with open(log, 'a') as out:
    for name, test, why in failures:
        out.write(f'\nFAILED {name} | {test}\n{plain(why)[:1500]}\n')
if failures:
    print(f'{len(failures)} tests failed:')
for name, test, why in failures[:10]:
    print(f'{name} | {test[:120]} | ' + ' '.join(plain(why).split())[:200])
