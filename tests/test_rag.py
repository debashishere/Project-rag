import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

os.environ['RAG_HOME'] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).parent.parent))
import rag


class RagTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.write('rag.json', json.dumps({'sources': [{'name': 'app', 'path': '.', 'skip': ['old']}]}))
        self.write('src/lotClaims.ts', 'export function takenLots() {\n  return "claim";\n}\n')
        self.write('src/run.ts', "import { takenLots } from './lotClaims';\nexport const start = () => takenLots();\n")
        self.write('docs/rules.md', '# Rules\n\nIntro.\n\n## Refund\n\nMoney goes back in five days.\n\n## Weather\n\nSunny.\n')
        self.project = rag.Project(self.dir / 'rag.json')

    def write(self, path, text):
        (self.dir / path).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / path).write_text(text)

    def git(self, *args):
        subprocess.run(['git', '-C', self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t.test', *args], check=True, capture_output=True)

    def found(self, text, **more):
        return [h['path'] for h in rag.Index(self.project).search(text, **more)]

    def test_finds_a_name_by_its_words_and_a_section_with_its_lines(self):
        rag.index(self.project)
        self.assertEqual(self.found('claims of a lot')[0], 'src/lotClaims.ts')
        hit = rag.Index(self.project).search('money refund')[0]
        self.assertIn('Money goes back', '\n'.join((self.dir / hit['path']).read_text().splitlines()[hit['first'] - 1:hit['last']]))

    def test_follows_changed_and_deleted_files(self):
        rag.index(self.project)
        self.write('docs/rules.md', '# Rules\n\nElephants only.\n')
        (self.dir / 'src/run.ts').unlink()
        count = rag.index(self.project)
        self.assertEqual((count['changed'], count['removed'], count['new']), (1, 1, 0))
        self.assertEqual(self.found('refund'), [])
        self.assertEqual(self.found('elephants'), ['docs/rules.md'])

    def test_never_keeps_secrets_or_skipped_folders(self):
        rag.index(self.project)
        self.write('src/env.ts', 'const zebra = 1;')
        rag.index(self.project)
        self.assertEqual(self.found('zebra'), ['src/env.ts'])
        self.write('src/env.ts', 'const zebra = "AKIA' + 'A' * 16 + '";')  # A key is added later
        self.write('.env.md', 'zebra')
        self.write('old/a.md', 'zebra')
        self.write('node_modules/a.js', 'zebra')
        rag.index(self.project)
        self.assertEqual(self.found('zebra'), [])
        self.assertFalse(b'zebra' in self.project.database.read_bytes())

    def test_a_missing_folder_leaves_the_index_as_it_was(self):
        rag.index(self.project)
        self.write('rag.json', json.dumps({'sources': [{'name': 'app', 'path': 'gone'}]}))
        with self.assertRaises(rag.Problem):
            rag.index(rag.Project(self.dir / 'rag.json'))
        self.assertTrue(self.found('refund'))

    def test_pack_keeps_the_budget_and_names_who_uses_changed_code(self):
        self.git('init', '-q')
        self.git('add', '.')
        self.git('commit', '-qm', 'first')
        self.write('src/lotClaims.ts', 'export function takenLots() {\n  return "other";\n}\n')
        for n in range(60):
            self.write(f'src/claim{n}.ts', f'export function claim{n}() {{\n' + '  claim();\n' * 80 + '}\n')
        rag.index(self.project)
        run = subprocess.run([sys.executable, Path(rag.__file__), '--config', self.dir / 'rag.json', 'pack', '-', '--budget', '3000', '--changed', 'app:HEAD'],
                             input='Lot claims', capture_output=True, text=True)
        self.assertEqual(run.stderr, '')
        self.assertIn('src/run.ts: takenLots', run.stdout)
        self.assertLess(rag.tokens(run.stdout), 3100)
        self.assertEqual(run.stdout.count('```') % 2, 0)

    def test_learns_from_earlier_commits(self):
        self.git('init', '-q')
        for name in ('alpha', 'beta'):
            self.write(f'src/{name}.ts', 'export const x = 1;\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'first')
        for name, message in (('alpha', 'weather icons'), ('beta', 'invoice rounding')):
            self.write(f'src/{name}.ts', 'export const x = 2;\n')
            self.git('commit', '-qam', message)
        rag.index(self.project)
        ranked = [p for _, p in rag.Index(self.project).rank_files('invoice rounding')]
        self.assertLess(ranked.index('src/beta.ts'), ranked.index('src/alpha.ts'))
        ranked = [p for _, p in rag.Index(self.project).rank_files('weather icons')]
        self.assertLess(ranked.index('src/alpha.ts'), ranked.index('src/beta.ts'))

    def test_odd_input_is_no_crash(self):
        rag.index(self.project)
        for text in ('', '"', 'AND OR NOT *', "it's (a) \"test\" -- ;", '日本語'):
            self.found(text)
            rag.pack(rag.Index(self.project), text, 500)


if __name__ == '__main__':
    unittest.main()
