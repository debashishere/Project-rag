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


if __name__ == '__main__':
    unittest.main()
