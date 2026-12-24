import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import bench


class BenchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.rag_home = self.root / 'rag_home'
        self.rag_home.mkdir()
        self.old_rag_home = os.environ.get('RAG_HOME')
        os.environ['RAG_HOME'] = str(self.rag_home)
        self.addCleanup(self._restore_rag_home)

        self.git('init', '-q')
        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 1;\n}\n')
        self.write('src/beta.ts', 'export function betaClaim() {\n  return 2;\n}\n')
        self.write('src/gamma.ts', 'export function gammaClaim() {\n  return 3;\n}\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline setup')
        self.baseline = self.head()

    def _restore_rag_home(self):
        if self.old_rag_home is None:
            os.environ.pop('RAG_HOME', None)
        else:
            os.environ['RAG_HOME'] = self.old_rag_home

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def git(self, *args, cwd=None):
        return subprocess.run(
            ['git', '-C', str(cwd or self.repo), '-c', 'user.name=t', '-c', 'user.email=t@t.test', *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def head(self, cwd=None):
        return self.git('rev-parse', 'HEAD', cwd=cwd)

    def test_multi_commit_case_checks_out_before_base_and_evaluates_full_range(self):
        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 10;\n}\n')
        self.git('commit', '-qam', 'ticket first commit')
        first = self.head()

        self.write('src/gamma.ts', 'export function gammaClaim() {\n  return 15;\n}\n')
        self.git('commit', '-qam', 'ticket middle commit')

        self.write('src/beta.ts', 'export function betaClaim() {\n  return 20;\n}\n')
        self.git('commit', '-qam', 'ticket third commit')
        last = self.head()

        multi_case = {'base': first, 'commit': last, 'task': 'alphaClaim betaClaim gammaClaim'}
        bench.prepare((str(self.repo), multi_case, str(self.work), [{}]))
        checkout = self.work / f'{first}-{last}' / 'code'
        self.assertEqual(self.head(checkout), self.baseline)
        self.assertEqual(self.git('rev-list', '--count', 'HEAD', cwd=checkout), '1')

        _, changed, _, _ = bench.measure((str(self.repo), multi_case, str(self.work), [{}]))
        self.assertEqual(sorted(changed), ['src/alpha.ts', 'src/beta.ts', 'src/gamma.ts'])

        single_work = self.root / 'work_single'
        single_work.mkdir()
        single_case = {'commit': last, 'task': 'betaClaim'}
        bench.prepare((str(self.repo), single_case, str(single_work), [{}]))
        self.assertEqual(self.git('rev-list', '--count', 'HEAD', cwd=single_work / last / 'code'), '3')
        _, single_changed, _, _ = bench.measure((str(self.repo), single_case, str(single_work), [{}]))
        self.assertEqual(single_changed, ['src/beta.ts'])

    def test_diff_evaluation_counts_newly_added_files_alongside_modified_files(self):
        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 10;\n}\n')
        self.write('src/added_first.ts', 'export function addedFirst() {\n  return 1;\n}\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'modify alpha and add first')
        first = self.head()

        self.write('src/added_second.ts', 'export function addedSecond() {\n  return 2;\n}\n')
        self.write('docs/notes.md', '# Notes\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'add second and docs')
        second = self.head()

        multi_case = {'base': first, 'commit': second, 'task': 'alphaClaim'}
        _, changed, ranked, results = bench.measure((str(self.repo), multi_case, str(self.work), [{}]))
        self.assertEqual(sorted(changed), ['src/added_first.ts', 'src/added_second.ts', 'src/alpha.ts'])
        self.assertIn('src/alpha.ts', ranked[:10])
        self.assertAlmostEqual(results[0][0], 1 / 3)

        single_work = self.root / 'work_added_only'
        single_work.mkdir()
        single_case = {'commit': second, 'task': 'addedSecond'}
        _, single_changed, _, single_results = bench.measure((str(self.repo), single_case, str(single_work), [{}]))
        self.assertEqual(single_changed, ['src/added_second.ts'])
        self.assertEqual(single_results[0][0], 0.0)

    def test_measure_separates_file_list_recall_from_code_hunk_recall_by_budget(self):
        big_body_a = '\n'.join(f'  const stepA{i} = "claimAlphaToken_{i}_padding";' for i in range(8))
        big_body_b = '\n'.join(f'  const stepB{i} = "claimBetaToken_{i}_padding_text_value";' for i in range(40))
        self.write('src/alpha.ts', f'export function alphaClaim() {{\n{big_body_a}\n  return 1;\n}}\n')
        self.write('src/beta.ts', f'export function betaClaim() {{\n{big_body_b}\n  return 2;\n}}\n')
        self.git('commit', '-qam', 'expand alpha and beta bodies')

        self.write('src/alpha.ts', f'export function alphaClaim() {{\n{big_body_a}\n  return 10;\n}}\n')
        self.write('src/beta.ts', f'export function betaClaim() {{\n{big_body_b}\n  return 20;\n}}\n')
        self.git('commit', '-qam', 'update alpha and beta')
        target = self.head()

        case = {'commit': target, 'task': 'alphaClaim betaClaim'}
        tight_work = self.root / 'work_tight'
        tight_work.mkdir()
        _, changed, _, tight_results = bench.measure((str(self.repo), case, str(tight_work), [{}], 400))
        self.assertEqual(sorted(changed), ['src/alpha.ts', 'src/beta.ts'])
        self.assertEqual(len(tight_results[0]), 7)
        self.assertEqual(tight_results[0][5], 1.0)
        self.assertEqual(tight_results[0][6], 0.5)

        wide_work = self.root / 'work_wide'
        wide_work.mkdir()
        _, _, _, wide_results = bench.measure((str(self.repo), case, str(wide_work), [{}], 8000))
        self.assertEqual(wide_results[0][5], 1.0)
        self.assertEqual(wide_results[0][6], 1.0)

    def test_cli_positional_invocation_defaults_to_8000_and_reports_seven_metrics(self):
        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 10;\n}\n')
        self.git('commit', '-qam', 'update alpha')
        c1 = self.head()
        self.write('src/beta.ts', 'export function betaClaim() {\n  return 20;\n}\n')
        self.git('commit', '-qam', 'update beta')
        c2 = self.head()

        cases_file = self.root / 'cases.json'
        cases_file.write_text(json.dumps([
            {'name': 'c1', 'commit': c1, 'task': 'alphaClaim'},
            {'name': 'c2', 'commit': c2, 'task': 'betaClaim'},
        ]))
        bench_py = Path(__file__).parent.parent / 'bench.py'

        proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(self.work), 'all', '{}', '{"path": 1}'],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn('pack of 8000: file list / code', proc.stdout)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertTrue(any(line.startswith('    better, worse, equal:') and len(line.split()) == 10 for line in lines), proc.stdout)

        tune_work = self.root / 'work_tune'
        tune_work.mkdir()
        tune_proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(tune_work), 'tune'],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn('c1', tune_proc.stdout)
        self.assertNotIn('c2', tune_proc.stdout)
        self.assertIn('pack of 8000: file list / code', tune_proc.stdout)

    def test_cli_budget_config_and_single_setting_distinguishes_cutoff_from_missed(self):
        big_body_a = '\n'.join(f'  const stepA{i} = "claimAlphaToken_{i}_padding";' for i in range(8))
        big_body_b = '\n'.join(f'  const stepB{i} = "claimBetaToken_{i}_padding_text_value";' for i in range(40))
        self.write('src/alpha.ts', f'export function alphaClaim() {{\n{big_body_a}\n  return 1;\n}}\n')
        self.write('src/beta.ts', f'export function betaClaim() {{\n{big_body_b}\n  return 2;\n}}\n')
        self.git('commit', '-qam', 'expand alpha and beta bodies')

        self.write('src/alpha.ts', f'export function alphaClaim() {{\n{big_body_a}\n  return 10;\n}}\n')
        self.write('src/beta.ts', f'export function betaClaim() {{\n{big_body_b}\n  return 20;\n}}\n')
        self.write('src/delta.ts', 'export function brandNewDelta() {\n  return 99;\n}\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'update alpha and beta, add delta')
        target = self.head()

        cases_file = self.root / 'cases.json'
        cases_file.write_text(json.dumps([{'name': 't9', 'commit': target, 'task': 'alphaClaim betaClaim'}]))
        bench_py = Path(__file__).parent.parent / 'bench.py'

        env_tight = {**os.environ, 'BENCH_BUDGET': '400'}
        tight_work = self.root / 'work_cli_tight'
        tight_work.mkdir()
        tight_proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(tight_work)],
            env=env_tight,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn('pack of 400: file list / code', tight_proc.stdout)
        case_line = next(line for line in tight_proc.stdout.splitlines() if line.startswith('t9'))
        self.assertIn(' 1 of  3 packed ( 2 ranked)', case_line)
        self.assertIn('budget cutoff: beta.ts', case_line)
        self.assertIn('missed: delta.ts', case_line)

        wide_work = self.root / 'work_cli_wide'
        wide_work.mkdir()
        wide_proc = subprocess.run(
            [sys.executable, str(bench_py), '--budget', '8000', str(self.repo), str(cases_file), str(wide_work)],
            env=env_tight,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn('pack of 8000: file list / code', wide_proc.stdout)
        wide_case_line = next(line for line in wide_proc.stdout.splitlines() if line.startswith('t9'))
        self.assertIn(' 2 of  3 packed ( 2 ranked)', wide_case_line)
        self.assertNotIn('budget cutoff:', wide_case_line)
        self.assertIn('missed: delta.ts', wide_case_line)

    def test_measure_case_scores_test_and_doc_files_separately_from_code(self):
        self.write('tests/alpha.test.ts', 'import { alphaClaim } from "../src/alpha";\ntest("alphaClaim works", () => expect(alphaClaim()).toBe(1));\n')
        self.write('docs/alpha.md', '# Alpha Guide\n\nExplains alphaClaim behavior and usage.\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'add alpha test and doc')

        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 42;\n}\n')
        self.write('tests/alpha.test.ts', 'import { alphaClaim } from "../src/alpha";\ntest("alphaClaim works", () => expect(alphaClaim()).toBe(42));\n')
        self.write('docs/alpha.md', '# Alpha Guide\n\nExplains alphaClaim behavior, return value 42, and usage.\n')
        self.git('commit', '-qam', 'update alpha code, test, and doc')
        mixed_commit = self.head()

        self.write('src/beta.ts', 'export function betaClaim() {\n  return 20;\n}\n')
        self.git('commit', '-qam', 'update beta code only')
        code_only_commit = self.head()

        mixed_case = {'commit': mixed_commit, 'task': 'alphaClaim guide'}
        measured = bench.measure_case((str(self.repo), mixed_case, str(self.work), [{}], 8000))
        self.assertEqual(measured['changed']['code'], ['src/alpha.ts'])
        self.assertEqual(measured['changed']['test'], ['tests/alpha.test.ts'])
        self.assertEqual(measured['changed']['doc'], ['docs/alpha.md'])
        self.assertEqual(measured['results'][0][0], 1.0)
        self.assertEqual(measured['test_results'], [[1.0, 1.0, 1.0]])
        self.assertEqual(measured['doc_results'], [[1.0, 1.0, 1.0]])
        self.assertIn('tests/alpha.test.ts', measured['nearby_tests'])
        self.assertIn('docs/alpha.md', measured['packed_docs'])

        # Legacy 4-tuple measure() keeps code-only changed list and 7 code metrics
        _, changed, _, results = bench.measure((str(self.repo), mixed_case, str(self.work), [{}], 8000))
        self.assertEqual(changed, ['src/alpha.ts'])
        self.assertEqual(len(results[0]), 7)

        code_only_work = self.root / 'work_code_only'
        code_only_work.mkdir()
        code_only_case = {'commit': code_only_commit, 'task': 'betaClaim'}
        code_only = bench.measure_case((str(self.repo), code_only_case, str(code_only_work), [{}], 8000))
        self.assertEqual(code_only['changed'], {'code': ['src/beta.ts'], 'test': [], 'doc': []})
        self.assertIsNone(code_only['test_results'])
        self.assertIsNone(code_only['doc_results'])

    def test_cli_reports_test_and_doc_recall_averaged_only_over_touching_cases(self):
        self.write('tests/alpha.test.ts', 'import { alphaClaim } from "../src/alpha";\ntest("alphaClaim", () => expect(alphaClaim()).toBe(1));\n')
        self.write('docs/alpha.md', '# Alpha Guide\n\nExplains alphaClaim behavior.\n')
        self.write('docs/beta_notes.md', '# Beta Notes\n\nExplains betaNotesDoc token.\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'add tests and docs')

        self.write('src/alpha.ts', 'export function alphaClaim() {\n  return 42;\n}\n')
        self.write('tests/alpha.test.ts', 'import { alphaClaim } from "../src/alpha";\ntest("alphaClaim", () => expect(alphaClaim()).toBe(42));\n')
        self.write('docs/alpha.md', '# Alpha Guide\n\nExplains alphaClaim behavior 42.\n')
        self.git('commit', '-qam', 'mixed code test doc')
        mixed_commit = self.head()

        self.write('src/beta.ts', 'export function betaClaim() {\n  return 20;\n}\n')
        self.git('commit', '-qam', 'code only beta')
        code_only_commit = self.head()

        self.write('docs/beta_notes.md', '# Beta Notes\n\nExplains betaNotesDoc token updated.\n')
        self.git('commit', '-qam', 'doc only beta notes')
        doc_only_commit = self.head()

        cases_file = self.root / 'cases.json'
        cases_file.write_text(json.dumps([
            {'name': 'mixed', 'commit': mixed_commit, 'task': 'alphaClaim guide'},
            {'name': 'codeonly', 'commit': code_only_commit, 'task': 'betaClaim'},
            {'name': 'doconly', 'commit': doc_only_commit, 'task': 'betaNotesDoc'},
        ]))
        bench_py = Path(__file__).parent.parent / 'bench.py'

        proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(self.work)],
            check=True,
            capture_output=True,
            text=True,
        )
        out = proc.stdout
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        tests_hdr = 'tests found in (1 cases): first 8 / 25 test files | pack of 8000: Tests nearby'
        docs_hdr = 'docs found in (2 cases): first 10 / 25 of search | pack of 8000: Documents and notes'
        self.assertIn(tests_hdr, lines)
        self.assertIn(docs_hdr, lines)
        self.assertEqual(lines[lines.index(tests_hdr) + 1], '100% /100% | 100%')
        self.assertEqual(lines[lines.index(docs_hdr) + 1], '100% /100% | 100%')
        self.assertIn('100% /100% /100% | 100% /100% | 100% /100%', lines)
        self.assertIn('tests:  1 of  1 nearby ( 1 ranked)', out)
        self.assertEqual(out.count('docs:   1 of  1 packed ( 1 searched)'), 2, out)

        compare_work = self.root / 'work_compare'
        compare_work.mkdir()
        compare_proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(compare_work), 'all', '{}', '{"path": 1}'],
            check=True,
            capture_output=True,
            text=True,
        )
        bwe_lines = [line for line in compare_proc.stdout.splitlines() if line.startswith('    better, worse, equal:')]
        self.assertEqual(len(bwe_lines), 3, compare_proc.stdout)

    def test_cli_code_only_run_omits_test_and_doc_summaries_without_errors(self):
        self.write('src/beta.ts', 'export function betaClaim() {\n  return 20;\n}\n')
        self.git('commit', '-qam', 'code only beta')
        c1 = self.head()

        cases_file = self.root / 'cases.json'
        cases_file.write_text(json.dumps([{'name': 'c1', 'commit': c1, 'task': 'betaClaim'}]))
        bench_py = Path(__file__).parent.parent / 'bench.py'

        proc = subprocess.run(
            [sys.executable, str(bench_py), str(self.repo), str(cases_file), str(self.work)],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertNotIn('tests found in', proc.stdout)
        self.assertNotIn('docs found in', proc.stdout)
        self.assertIn('pack of 8000: file list / code', proc.stdout)


if __name__ == '__main__':
    unittest.main()
