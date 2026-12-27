import contextlib, io, json, os, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path

os.environ['RAG_HOME'] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).parent.parent))
import rag


# Stands for llama-server: near texts are those about the same subject, whatever their words. It notes every text it gets
FAKE = f'''#!{sys.executable}
import http.server, json, os, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
(here / 'pid').write_text(str(os.getpid()))
class Answer(http.server.BaseHTTPRequestHandler):
    def reply(self, data):
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(data).encode())
    def do_GET(self):
        self.reply({{}})
    def do_POST(self):
        texts = json.loads(self.rfile.read(int(self.headers['Content-Length'])))['input']
        with open(here / 'seen', 'a') as seen:
            seen.write(''.join(json.dumps(t) + '\\n' for t in texts))
        money = lambda t: any(w in t.lower() for w in ('money', 'reimburse'))
        self.reply({{'data': [{{'index': i, 'embedding': [1.0, 0.0] if money(t) else [0.0, 1.0]}} for i, t in enumerate(texts)]}})
    def address_string(self): return ''
    def log_message(self, *a): pass
socketserver.UnixStreamServer(sys.argv[sys.argv.index('--host') + 1], Answer).serve_forever()
'''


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
        with rag.Index(self.project) as idx:
            return [h['path'] for h in idx.search(text, **more)]

    def test_finds_a_name_by_its_words_and_a_section_with_its_lines(self):
        rag.index(self.project)
        self.assertEqual(self.found('claims of a lot')[0], 'src/lotClaims.ts')
        with rag.Index(self.project) as idx:
            hit = idx.search('money refund')[0]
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
        self.write('src/new.ts', 'const zebra = "sk-pro' + 'j-' + 'a' * 24 + '";')
        self.write('src/token.ts', 'const zebra = "github_pa' + 't_' + 'a' * 24 + '";')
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
        with rag.Index(self.project) as idx:
            ranked = [p for _, p in idx.rank_files('invoice rounding')]
            self.assertLess(ranked.index('src/beta.ts'), ranked.index('src/alpha.ts'))
            ranked = [p for _, p in idx.rank_files('weather icons')]
        self.assertLess(ranked.index('src/alpha.ts'), ranked.index('src/beta.ts'))

    def with_vectors(self, server=FAKE):
        self.write('model/server', server)
        (self.dir / 'model/server').chmod(0o700)
        self.write('model/m.gguf', '')
        self.write('rag.json', json.dumps({'sources': [{'name': 'app', 'path': '.', 'skip': ['old', 'model']}],
                                           'vectors': {'server': 'model/server', 'model': 'model/m.gguf'}}))
        self.project = rag.Project(self.dir / 'rag.json')

    def seen(self):
        """What the model got since the last time."""
        file = self.dir / 'model/seen'
        texts = [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
        file.unlink(missing_ok=True)
        return texts

    def test_finds_by_meaning_and_embeds_only_what_changed(self):
        rag.index(self.project)
        self.assertEqual(self.found('reimbursement'), [])
        self.with_vectors()
        rag.index(self.project)
        with rag.Index(self.project) as idx:
            self.assertEqual(len(self.seen()), idx.total)
            hit = idx.search('reimbursement')[0]
        self.assertIn('Money goes back', hit['body'])
        self.write('src/money.ts', 'export const x = 1;\n')
        self.seen()
        rag.index(self.project)
        self.assertEqual([t.split('\n')[0] for t in self.seen()], ['src/money.ts'])
        with rag.Index(self.project) as idx:
            self.assertEqual(idx.rank_files('reimbursement')[0], ('app', 'src/money.ts'))
        with self.assertRaises(ProcessLookupError):  # The server ended
            os.kill(int((self.dir / 'model/pid').read_text()), 0)

    def test_the_pack_command_uses_vectors_only_when_told(self):
        self.with_vectors()
        rag.index(self.project)
        settings = json.loads((self.dir / 'rag.json').read_text())
        for pack, asked in ((False, False), (True, True)):
            settings['vectors']['pack'] = pack
            self.write('rag.json', json.dumps(settings))
            self.seen()
            with rag.Index(rag.Project(self.dir / 'rag.json')) as idx:
                rag.pack(idx, 'money', 3000)
            self.assertEqual(bool(self.seen()), asked)
            subprocess.run([sys.executable, Path(rag.__file__), '--config', self.dir / 'rag.json', 'pack', '-'], input='money', text=True, check=True, capture_output=True)
            self.assertEqual(bool(self.seen()), asked)

    def test_search_fetches_hits_in_one_query_and_surfaces_db_errors(self):
        for n in range(5):
            self.write(f'src/extra{n}.ts', f'export function claimItem{n}() {{ return "claim"; }}\n')
        rag.index(self.project)
        with rag.Index(self.project) as idx:
            queries = []
            idx.db.set_trace_callback(queries.append)
            hits = idx.search('claim', limit=5)
            idx.db.set_trace_callback(None)
        self.assertGreaterEqual(len(hits), 3)
        per_hit = [q for q in queries if 'FROM pieces p JOIN files f' in q]
        self.assertEqual(len(per_hit), 1, per_hit)

        self.with_vectors()
        rag.index(self.project)
        with contextlib.closing(sqlite3.connect(self.project.database)) as conn:
            with conn:
                conn.execute('DROP TABLE vectors')
                conn.execute('CREATE TABLE vectors (broken INTEGER)')  # Not missing-table error
        with rag.Index(self.project) as idx:
            with self.assertRaises(sqlite3.OperationalError):
                idx.near('money')

    def test_index_and_search_close_database_connections(self):
        import gc, warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', ResourceWarning)
            rag.index(self.project)
            with rag.Index(self.project) as idx:
                idx.search('claim')
            gc.collect()
        unclosed = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(unclosed, [], [str(w.message) for w in unclosed])

    def test_secrets_are_not_embedded_and_removed_text_loses_its_vectors(self):
        self.with_vectors()
        self.write('src/env.ts', 'const zebra = 1;')
        rag.index(self.project)
        def count():
            with contextlib.closing(sqlite3.connect(self.project.database)) as conn:
                return conn.execute('SELECT count(*) FROM vectors').fetchone()[0]
        before = count()
        self.seen()
        self.write('src/env.ts', 'const zebra = "AKIA' + 'A' * 16 + '";')
        rag.index(self.project)
        self.assertEqual((count(), self.seen()), (before - 1, []))

    def test_a_broken_model_leaves_the_keywords_with_one_warning(self):
        rag.index(self.project)
        task = 'claims of a lot'
        with rag.Index(self.project) as idx:
            plain = rag.pack(idx, task, 3000)
        for server in ('#!/bin/sh\nexit 1\n', FAKE.replace("[1.0, 0.0] if", "1 / 0 if")):
            self.with_vectors()
            rag.index(self.project)
            self.write('src/money.ts', 'const money = 1;\n')
            self.write('model/server', server)
            def pack_money():
                self.project.vectors['pack'] = True
                with rag.Index(self.project) as idx:
                    return rag.pack(idx, 'money', 3000)
            for work in (lambda: rag.index(self.project), pack_money):
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    work()
                self.assertEqual(errors.getvalue().count('rag: '), 1, errors.getvalue())
            (self.dir / 'src/money.ts').unlink()
            with contextlib.redirect_stderr(io.StringIO()):
                rag.index(self.project)
                self.assertEqual(self.found(task)[0], 'src/lotClaims.ts')
        self.write('model/server', '#!/bin/sh\nexit 1\n')
        with contextlib.redirect_stderr(io.StringIO()):
            with rag.Index(self.project) as idx:
                self.assertEqual(rag.pack(idx, task, 3000), plain)

    def test_copies_of_the_project_do_not_flood_the_index(self):
        rag.index(self.project)
        for n in range(30):
            self.write(f'review/copy{n}/lotClaims.ts', f'export const takenLots = {n};\n')
        before = rag.MANY_NEW
        rag.MANY_NEW = 10
        self.addCleanup(setattr, rag, 'MANY_NEW', before)
        with self.assertRaisesRegex(rag.Problem, '"review" of the source "app"'):
            rag.index(self.project)
        self.assertEqual(self.found('takenLots'), ['src/lotClaims.ts', 'src/run.ts'])  # The last good index still works
        self.assertEqual(rag.index(self.project, grow=True)['new'], 30)

    def limit_copies(self, most):
        before = rag.MANY_COPIES
        rag.MANY_COPIES = most
        self.addCleanup(setattr, rag, 'MANY_COPIES', before)

    def test_one_copy_of_the_project_is_refused(self):
        self.limit_copies(2)
        rag.index(self.project)
        for path in ('src/lotClaims.ts', 'src/run.ts', 'docs/rules.md'):
            self.write(f'backup/{path}', (self.dir / path).read_text())
        with self.assertRaisesRegex(rag.Problem, '3 new files are exact copies.*"backup" of the source "app"'):
            rag.index(self.project)
        self.assertEqual(self.found('takenLots'), ['src/lotClaims.ts', 'src/run.ts'])  # The last good index still works
        self.assertEqual(rag.index(self.project, grow=True)['new'], 3)
        self.assertEqual(rag.index(self.project)['same'], 6)  # Accepted once, not asked again

    def test_copies_are_also_refused_in_the_first_index(self):
        self.limit_copies(2)
        for n in range(3):
            self.write(f'backup{n}/lotClaims.ts', (self.dir / 'src/lotClaims.ts').read_text())
        with self.assertRaisesRegex(rag.Problem, 'exact copies'):
            rag.index(self.project)

    def test_a_moved_folder_is_no_copy(self):
        self.limit_copies(0)
        rag.index(self.project)
        (self.dir / 'src').rename(self.dir / 'lib')
        count = rag.index(self.project)
        self.assertEqual((count['new'], count['removed']), (2, 2))

    def test_odd_input_is_no_crash(self):
        rag.index(self.project)
        with rag.Index(self.project) as idx:
            for text in ('', '"', 'AND OR NOT *', "it's (a) \"test\" -- ;", '日本語'):
                self.found(text)
                rag.pack(idx, text, 500)

    def test_shared_vectors_and_split_vector_helpers(self):
        self.with_vectors()
        rag.index(self.project)
        shared_path = self.dir / 'shared.sqlite'
        with contextlib.closing(sqlite3.connect(self.project.database)) as src, contextlib.closing(sqlite3.connect(shared_path)) as dst:
            src.backup(dst)
            with dst:
                dst.execute('CREATE TABLE tasks (task TEXT PRIMARY KEY, vector BLOB)')
                from array import array
                dst.execute('INSERT INTO tasks VALUES (?, ?)', ('money', array('f', [1.0, 0.0]).tobytes()))
        with rag.Index(self.project) as idx:
            idx.use_shared_vectors(shared_path, 'money')
            self.assertEqual(list(idx.asked['money']), [1.0, 0.0])
            self.assertTrue(idx.near('money'))

    def test_index_runs_at_the_same_time_wait_for_each_other(self):
        self.git('init', '-q')
        for n in range(200):
            self.write(f'src/many{n}.ts', f'export const many{n} = "claim";\n' * 20)
        for message in ('first', 'second'):  # Once without an index, once with one
            self.write('src/run.ts', f'export const {message} = 1;\n')
            self.git('add', '.')
            self.git('commit', '-qm', message)
            runs = [subprocess.Popen([sys.executable, Path(rag.__file__), '--config', self.dir / 'rag.json', 'index'], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for _ in range(4)]
            self.assertEqual([run.communicate()[1] for run in runs], [''] * 4)
            self.assertIn('src/run.ts', self.found(message))

    def test_an_empty_index_is_told(self):
        rag.connect(self.project, must_exist=False).close()  # What a kill during the first index leaves
        with self.assertRaisesRegex(rag.Problem, 'index is empty'):
            self.found('claim')

    def test_git_knows_files_with_unusual_names(self):
        names = ['src/zähler.ts', 'src/a "b" c.ts']
        self.git('init', '-q')
        for n, name in enumerate(names):
            self.write(name, f'export function takenThings{n}() {{}}\n')
            self.write(f'src/user{n}.ts', f'takenThings{n}();\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'first')
        rag.index(self.project)
        with rag.Index(self.project) as idx:
            files = json.loads(idx.db.execute('SELECT files FROM commits').fetchone()[0])
        self.assertLessEqual(set(names), set(files))
        self.assertIn('docs/rules.md', files)
        for name in names:
            self.write(name, 'export const x = 1;\n')
        run = subprocess.run([sys.executable, Path(rag.__file__), '--config', self.dir / 'rag.json', 'pack', '-', '--changed', 'app:HEAD'], input='x', capture_output=True, text=True)
        self.assertIn('src/user0.ts: takenThings0', run.stdout)
        self.assertIn('src/user1.ts: takenThings1', run.stdout)

    def test_a_model_that_hangs_is_ended(self):
        self.with_vectors(FAKE.replace('import http.server,', 'import signal, time, http.server,').replace("(here / 'pid')", "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n(here / 'pid')")
                          .replace('socketserver.UnixStreamServer', 'time.sleep(30)\nsocketserver.UnixStreamServer'))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            rag.index(self.project, 4)  # Long enough for the fake model to start on a busy computer
        self.assertIn('too slow', errors.getvalue())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.dir / 'model/pid').read_text()), 0)


if __name__ == '__main__':
    unittest.main()
