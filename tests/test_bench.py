import os, shutil, subprocess, sys, tempfile, unittest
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


if __name__ == '__main__':
    unittest.main()
