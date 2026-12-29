#!/usr/bin/env python3
"""Finds the pieces of a project that matter for one task, so an AI reads less. See README.md."""
import argparse, contextlib, fnmatch, hashlib, http.client, json, math, operator, os, re, signal, socket, sqlite3, subprocess, sys, tempfile, time
from array import array
from collections import Counter
from pathlib import Path

VERSION = '3'  # Change it when the pieces are cut differently: every index is then made again
CODE = {'.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.py', '.sh', '.go', '.rs', '.java', '.kt', '.rb', '.php', '.cs', '.swift', '.sql', '.css', '.vue', '.svelte'}
TEXT = {'.md', '.mdx', '.txt', '.rst', '.yml', '.yaml', '.toml', '.html'}
SKIP_DIRS = {'node_modules', '.git', 'dist', 'build', 'coverage', 'venv', '.venv', '__pycache__', '.next', 'target', 'vendor'}
# Never read, whatever the settings say
PRIVATE = ['.env', '.env.*', '*.env', '*.pem', '*.key', '*.p12', '*.pfx', 'id_rsa*', 'id_ed25519*', '*credential*', '*secret*.json', '.npmrc', '.netrc']
KEYS = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{35}\b|\bgh[pousr]_\w{30,}|\bsk_live_\w{10,}|\bgithub_pat_\w{20,}|\bsk-(?:ant|proj)-[\w-]{20,}|\bxox[bpas]-[\w-]{10,}')
MAX_FILE = 400_000
MAX_LINES = 90
STOP = set('a an and are as at be been but by can do does for from get has have if in into is it its no not of on one only or our out so that the their them then there these they this to was we what when where which who will with you your must should also each every more than after before still same new now all any may use used uses using see'.split())
STARTS = re.compile(r'^(export\b|(async )?function\b|class\b|abstract class\b|interface\b|type \w+|enum\b|const \w+ = (async )?(\(|function)|def |async def |func |fn |pub |public |router\.\w+\(|app\.\w+\(|agenda\.define\(|describe\(|  (it|test)(\.\w+)?\()')
NAME = re.compile(r'(?:function|class|interface|type|enum|const|let|var|def|func|fn)\s+(\w+)|[\'"`]([^\'"`]{3,80})[\'"`]')


# How much each sign counts when files are ranked. Measured with bench.py, see README.md
W = {'title': 3, 'terms': 20, 'k': 2, 'b': 0.3, 'path': 0.5, 'commits': 30, 'many': 0.5, 'history': 0.6, 'often': 0.3, 'together': 0.4, 'imports': 0.6, 'seeds': 10, 'vectors': 1.5, 'piece': 2}


class Problem(Exception):
    """Something the user can repair. Shown without a stack trace."""


class NoVectors(Exception):
    """The model gives no vectors. The search goes on with keywords."""


def words(text):
    """The words of a text. lotClaims also counts as lot and claims."""
    found = []
    for word in re.findall(r'[A-Za-z_][A-Za-z0-9_]+', text):
        parts = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+', word)
        found.append(word.lower())
        if len(parts) > 1:
            found += [p.lower() for p in parts if len(p) > 1]
    return found


def tokens(text):
    return len(text) // 4 + 1


# ---- Settings

class Project:
    def __init__(self, path):
        self.file = Path(path).expanduser().resolve()
        try:
            data = json.loads(self.file.read_text())
        except FileNotFoundError:
            raise Problem(f'No settings at {self.file}. Make them with: rag init')
        except ValueError as err:
            raise Problem(f'{self.file} is not valid JSON: {err}')
        self.sources = data.get('sources')
        if not self.sources or not all(isinstance(s, dict) and s.get('path') and s.get('name') for s in self.sources):
            raise Problem(f'{self.file}: "sources" needs at least one entry with "name" and "path"')
        names = [s['name'] for s in self.sources]
        if len(set(names)) != len(names):
            raise Problem(f'{self.file}: two sources have the same name')
        self.name = data.get('name') or self.file.parent.name
        self.skip = data.get('skip', [])
        self.vectors = data.get('vectors')
        if self.vectors and not (isinstance(self.vectors, dict) and self.vectors.get('server') and self.vectors.get('model')):
            raise Problem(f'{self.file}: "vectors" needs "server" (llama-server) and "model" (a .gguf file)')
        key = hashlib.sha1(str(self.file).encode()).hexdigest()[:10]
        home = Path(os.environ.get('RAG_HOME', '~/.cache/project-rag')).expanduser()
        self.database = home / f'{re.sub(r"[^A-Za-z0-9]+", "-", self.name)}-{key}.sqlite'

    def folder(self, source):
        folder = (self.file.parent / Path(source['path']).expanduser()).resolve()
        if not folder.is_dir():
            raise Problem(f'The folder of source "{source["name"]}" does not exist: {folder}')
        return folder

    def files(self, source):
        folder = self.folder(source)
        include, skip = source.get('include', ['*']), self.skip + source.get('skip', [])
        matches = lambda path, patterns: any(fnmatch.fnmatch(path, p) or path.startswith(p.rstrip('/') + '/') for p in patterns)
        for base, dirs, names in os.walk(folder):
            here = Path(base).relative_to(folder)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not matches(str(here / d), skip))
            for name in sorted(names):
                path = str(here / name)
                full = Path(base) / name
                if full.suffix.lower() not in CODE | TEXT or full.is_symlink():
                    continue
                if any(fnmatch.fnmatch(name.lower(), p) for p in PRIVATE) or matches(path, skip) or not matches(path, include):
                    continue
                yield path, full


# ---- Cutting files into pieces

def kind_of(path):
    if re.search(r'(^|/)(tests?|__tests__|e2e|spec)/|\.(test|spec)\.|(^|/)test_', path):
        return 'test'
    return 'code' if Path(path).suffix.lower() in CODE else 'doc'


def pieces(path, text):
    """(first line, last line, title, text) of each piece: a section of a document, a function of a program."""
    lines = text.splitlines()
    code = Path(path).suffix.lower() in CODE
    cuts, titles, trail, fenced = [0], {0: ''}, [], False
    for i, line in enumerate(lines):
        if code:
            if STARTS.match(line):
                start = i
                while start > cuts[-1] + 1 and re.match(r'\s*(//|/?\*|#|@)', lines[start - 1]):
                    start -= 1  # Its comment belongs to it
                name = NAME.search(line)
                titles[start] = next((g for g in name.groups() if g), '') if name else ''
                if start != cuts[-1]:
                    cuts.append(start)
        else:
            if line.startswith('```'):
                fenced = not fenced
            head = None if fenced else re.match(r'(#{1,6})\s+(.*)', line)
            if head:
                trail = [t for t in trail if t[0] < len(head[1])] + [(len(head[1]), head[2].strip())]
                titles[i] = ' > '.join(t[1] for t in trail)
                if i:
                    cuts.append(i)
    # Small neighbours stay together, long ones are divided
    result, start, names = [], None, []
    for n, cut in enumerate(cuts):
        end = cuts[n + 1] if n + 1 < len(cuts) else len(lines)
        if start is None:
            start, names = cut, []
        if titles.get(cut):
            names.append(titles[cut])
        if end - start < (12 if code else 4) and end < len(lines):
            continue
        for first in range(start, end, MAX_LINES):
            last = min(first + MAX_LINES, end)
            body = '\n'.join(lines[first:last])
            if body.strip():
                result.append((first + 1, last, ', '.join(names)[:200], body))
        start = None
    return result


# ---- Vectors: search by meaning, only when rag.json has "vectors"

MAX_TEXT = 4000  # Letters of a piece that the model reads
dot = getattr(math, 'sumprod', None) or (lambda a, b: sum(map(operator.mul, a, b)))


class Model:
    """The model in a llama-server of our own. It listens on a private socket file, not on a port, and ends with us."""
    # The shell waits for the end of its input. That comes when we close it, and also when we are killed
    SHELL = 'exec 3<&0; "$@" </dev/null & server=$!; { read -r _ <&3; kill $server; } & wait $server'

    def __init__(self, project, seconds):
        self.settings, self.end = project.vectors, time.monotonic() + seconds
        self.server, self.model = ((project.file.parent / Path(self.settings[k]).expanduser()).resolve() for k in ('server', 'model'))

    def __enter__(self):
        for file in (self.server, self.model):
            if not file.is_file():
                raise NoVectors(f'{file} does not exist')
        self.dir = tempfile.TemporaryDirectory(prefix='rag-')
        self.socket = f'{self.dir.name}/s.sock'
        command = [self.server, '-m', self.model, '--host', self.socket, '--offline', '--embedding', '-np', '4', '-c', '8192', '-b', '2048', '-ub', '2048']
        if self.settings.get('pooling'):
            command += ['--pooling', self.settings['pooling']]
        self.process = subprocess.Popen(['/bin/sh', '-c', self.SHELL, 'sh', *map(str, command)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            while self.ask('GET', '/health')[0] != 200:
                if self.process.poll() is not None:
                    raise NoVectors('the model does not start')
                time.sleep(0.05)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)  # The shell and the server
            self.process.wait()
        self.dir.cleanup()

    def ask(self, method, path, data=None):
        left = self.end - time.monotonic()
        if left <= 0:
            raise NoVectors('the model is too slow')
        web = http.client.HTTPConnection('localhost')
        web.sock = socket.socket(socket.AF_UNIX)
        web.sock.settimeout(left)
        try:
            web.sock.connect(self.socket)
            web.request(method, path, json.dumps(data) if data else None, {'Content-Type': 'application/json'})
            answer = web.getresponse()
            return answer.status, answer.read()
        except socket.timeout:
            raise NoVectors('the model is too slow')
        except (OSError, http.client.HTTPException):
            if data:
                raise NoVectors('the model stopped')
            return 0, b''  # Not ready yet
        finally:
            web.close()

    def embed(self, texts):
        status, answer = self.ask('POST', '/v1/embeddings', {'input': texts})
        if status == 200:
            try:
                return [array('f', d['embedding']) for d in sorted(json.loads(answer)['data'], key=lambda d: d['index'])]
            except (ValueError, KeyError, TypeError):
                raise NoVectors('the model gives no usable answer')
        if len(texts) > 1:  # One text is too long for the model: find it
            return [v for t in texts for v in self.embed([t])]
        if len(texts[0]) < 200:
            raise NoVectors(f'the model refuses a text (HTTP {status})')
        return self.embed([texts[0][:len(texts[0]) // 2]])


def vector_texts(db, settings):
    """{piece: (key, text)}. The same text and model give the same key, so nothing is embedded twice."""
    model = f'{Path(settings["model"]).name} {settings.get("pooling")} '
    result = {}
    for piece, path, title, body in db.execute('SELECT p.id, f.path, p.title, p.body FROM pieces p JOIN files f ON f.id = p.file'):
        text = f'{path}\n{title}\n{body}'[:MAX_TEXT]
        result[piece] = hashlib.sha1((model + text).encode()).hexdigest(), text
    return result


def ensure_vectors_table(db):
    db.execute('CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB)')


def query_text(settings, text):
    return ((settings or {}).get('query', '') + text)[:MAX_TEXT]


def prune_vectors(db, wanted):
    """Removed text also loses its vectors. Returns remaining stored vector keys."""
    ensure_vectors_table(db)
    known = {key for key, in db.execute('SELECT key FROM vectors')}
    db.executemany('DELETE FROM vectors WHERE key = ?', [(key,) for key in known - wanted.keys()])
    return known


def missing_vectors(db, project):
    """Gives the texts that still need a vector: {key: text}."""
    wanted = dict(vector_texts(db, project.vectors).values()) if project.vectors else {}
    known = prune_vectors(db, wanted)
    return {key: text for key, text in wanted.items() if key not in known}


def add_vectors(db, project, missing, seconds):
    """Embeds and saves in small steps: what is done stays done. Gives the number of new vectors."""
    todo, done = sorted(missing, key=lambda key: len(missing[key])), 0  # Similar lengths together are faster
    with Model(project, seconds) as model:
        while done < len(todo):
            keys = todo[done:done + 16]
            try:
                vectors = model.embed([missing[k] for k in keys])
            except NoVectors as err:
                raise NoVectors(f'{err}. {len(todo) - done} of {len(todo)} new pieces have no vector yet, the next "rag index" goes on')
            with db:
                db.executemany('INSERT OR REPLACE INTO vectors VALUES (?, ?)', [(k, v.tobytes()) for k, v in zip(keys, vectors)])
            done += len(keys)
    return done


# ---- The index

def connect(project, must_exist=True):
    if must_exist and not project.database.exists():
        raise Problem('There is no index yet. Make it with: rag index')
    project.database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(project.database, timeout=30)
    os.chmod(project.database, 0o600)
    db.execute('PRAGMA secure_delete = ON')
    if db.execute('PRAGMA user_version').fetchone()[0] != int(VERSION):
        if must_exist:
            raise Problem('The index is from another version. Make it again with: rag index')
        script = f'''
            DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS pieces; DROP TABLE IF EXISTS search;
            DROP TABLE IF EXISTS commits; DROP TABLE IF EXISTS history;
            CREATE TABLE files (id INTEGER PRIMARY KEY, source TEXT, path TEXT, hash TEXT, UNIQUE (source, path));
            CREATE TABLE pieces (id INTEGER PRIMARY KEY, file INTEGER, first INTEGER, last INTEGER, kind TEXT, title TEXT, body TEXT);
            CREATE INDEX piece_file ON pieces (file);
            CREATE VIRTUAL TABLE search USING fts5 (path, title, body, tokenize = 'porter unicode61');
            DROP TABLE IF EXISTS links; CREATE TABLE links (file INTEGER, target INTEGER);
            CREATE INDEX link_file ON links (file); CREATE INDEX link_target ON links (target);
            CREATE TABLE commits (id INTEGER PRIMARY KEY, source TEXT, hash TEXT, files TEXT, UNIQUE (source, hash));
            CREATE VIRTUAL TABLE history USING fts5 (body, tokenize = 'porter unicode61');
            PRAGMA user_version = {VERSION}'''
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('PRAGMA user_version').fetchone()[0] != int(VERSION):  # Not made by another run meanwhile
                for statement in script.split(';'):
                    db.execute(statement)
    return db


def forget(db, file):
    db.execute('DELETE FROM search WHERE rowid IN (SELECT id FROM pieces WHERE file = ?)', (file,))
    db.execute('DELETE FROM pieces WHERE file = ?', (file,))
    db.execute('DELETE FROM files WHERE id = ?', (file,))


IMPORT = re.compile(r"""(?:from|import|require\(|import\()\s*['"](\.[^'"]+)['"]""")
PY_IMPORT = re.compile(r'^\s*(?:from\s+(\.*[\w.]+)\s+import|import\s+([\w.]+))', re.M)


def index_links(db):
    """Which file imports which, for JavaScript, TypeScript and Python."""
    ids = {(s, p): i for i, s, p in db.execute('SELECT id, source, path FROM files')}
    bodies = {}
    for file, body in db.execute('SELECT file, body FROM pieces ORDER BY id'):
        bodies.setdefault(file, []).append(body)
    db.execute('DELETE FROM links')
    for (source, path), file in ids.items():
        text, here, ways = '\n'.join(bodies.get(file, [])), os.path.dirname(path), []
        if path.endswith('.py'):
            for a, b in PY_IMPORT.findall(text):
                ways += [os.path.normpath(os.path.join(here, (a or b).lstrip('.').replace('.', '/'))) + end for end in ('.py', '/__init__.py')]
        elif Path(path).suffix in CODE:
            for target in IMPORT.findall(text):
                base = os.path.normpath(os.path.join(here, target))
                ways += [base] + [re.sub(r'\.js$', '', base) + end for end in ('.ts', '.tsx', '.js', '.jsx', '/index.ts', '/index.tsx', '/index.js')]
        for target in {ids[source, way] for way in ways if (source, way) in ids} - {file}:
            db.execute('INSERT INTO links VALUES (?, ?)', (file, target))


def git(folder, *args):
    return subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True, errors='replace')


def index_history(db, source, folder):
    """The commits of this folder: which files changed for which words. Nothing when it has no git."""
    log = git(folder, 'log', '--no-merges', '-n', '3000', '--relative', '--name-only', '-z', '--format=%x01%H%x02%B%x02')
    now = {}
    for entry in log.stdout.split('\1')[1:] if log.returncode == 0 else []:
        commit, message, files = entry.split('\2', 2)
        files = [f.strip('\n') for f in files.split('\0') if f.strip()]
        if files and len(files) <= 60 and not KEYS.search(message):  # A huge commit says little about any file
            now[commit] = (message, files)
    known = dict(db.execute('SELECT hash, id FROM commits WHERE source = ?', (source,)))
    for commit in known.keys() - now.keys():  # Another branch, or a rewritten history
        db.execute('DELETE FROM history WHERE rowid = ?', (known[commit],))
        db.execute('DELETE FROM commits WHERE id = ?', (known[commit],))
    for commit in now.keys() - known.keys():
        message, files = now[commit]
        row = db.execute('INSERT INTO commits (source, hash, files) VALUES (?, ?, ?)', (source, commit, json.dumps(files))).lastrowid
        db.execute('INSERT INTO history (rowid, body) VALUES (?, ?)', (row, ' '.join(words(re.sub(r'(?m)^[\w-]+-by:.*', '', message)))))


MANY_NEW = 1000  # Fewer new files than this are never strange
MANY_COPIES = 200  # A project has a few equal files of its own. One old copy of a medium repo brings about 600


def most_new(added):
    (source, folder), _ = added.most_common(1)[0]
    return f'"{folder}" of the source "{source}"'


def index(project, seconds=None, grow=False):
    for source in project.sources:
        project.folder(source)  # A wrong path must not empty the index
    count, added, present, new = Counter(), Counter(), Counter(), []
    with contextlib.closing(connect(project, must_exist=False)) as db:
        with db:  # All of it or nothing
            db.execute('BEGIN IMMEDIATE')  # Another run ends first, so that what is read here stays true
            for source in project.sources:
                index_history(db, source['name'], project.folder(source))
            known = {(s, p): (i, h) for i, s, p, h in db.execute('SELECT id, source, path, hash FROM files')}
            before = len(known)
            for source in project.sources:
                for path, full in project.files(source):
                    try:
                        data = full.read_bytes()
                    except OSError:
                        count['unreadable'] += 1
                        continue
                    text = data.decode('utf-8', 'replace')
                    if len(data) > MAX_FILE or '\0' in text[:2000]:
                        count['too big'] += 1
                        continue
                    if KEYS.search(text):
                        count['with a key'] += 1  # Stays out, and an older copy is removed below
                        continue
                    digest = hashlib.sha1(data).hexdigest()
                    present[digest] += 1
                    old = known.pop((source['name'], path), None)
                    if old and old[1] == digest:
                        count['same'] += 1
                        continue
                    if old:
                        forget(db, old[0])
                    count['changed' if old else 'new'] += 1
                    if not old:
                        added[source['name'], path.split('/')[0]] += 1
                        new.append((source['name'], path.split('/')[0], digest))
                    file = db.execute('INSERT INTO files (source, path, hash) VALUES (?, ?, ?)', (source['name'], path, digest)).lastrowid
                    for first, last, title, body in pieces(path, text):
                        piece = db.execute('INSERT INTO pieces (file, first, last, kind, title, body) VALUES (?, ?, ?, ?, ?, ?)',
                                           (file, first, last, kind_of(path), title, body)).lastrowid
                        db.execute('INSERT INTO search (rowid, path, title, body) VALUES (?, ?, ?, ?)',
                                   (piece, ' '.join(words(path)), ' '.join(words(title)), ' '.join(words(body))))
            if before and count['new'] > max(before, MANY_NEW) and not grow:  # Usually copies of the project, which hide the real files
                raise Problem(f'{count["new"]} new files, but only {before} were known. The index stays as it was. Most are in '
                              f'{most_new(added)}. Add that to "skip", or run "rag index --grow" if they belong there')
            copies = Counter((source, folder) for source, folder, digest in new if present[digest] > 1)  # A moved file is there only once
            if sum(copies.values()) > MANY_COPIES and not grow:
                raise Problem(f'{sum(copies.values())} new files are exact copies of other files. The index stays as it was. Most are in '
                              f'{most_new(copies)}. Add that to "skip", or run "rag index --grow" if they belong there')
            for file, _ in known.values():
                forget(db, file)
                count['removed'] += 1
            if count.keys() & {'new', 'changed', 'removed'}:
                index_links(db)
            if count.keys() & {'changed', 'removed'}:  # Otherwise the words of old text stay in the file
                db.execute("INSERT INTO search (search) VALUES ('optimize')")
            missing = missing_vectors(db, project)
        if missing:
            try:
                count['new vectors'] = add_vectors(db, project, missing, seconds or project.vectors.get('seconds', 60))
            except NoVectors as err:
                print(f'rag: vectors: {err}', file=sys.stderr)
    return count


# ---- Search

class Index:
    def __init__(self, project):
        self.project = project
        self.db = connect(project)
        self.total = self.db.execute('SELECT count(*) FROM pieces').fetchone()[0]
        if not self.total:
            self.db.close()
            raise Problem('The index is empty. Make it with: rag index')
        self.asked = {}  # The vector of each text, so that one pack asks the model once
        self.vectors = None  # Read at the first question

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def use_shared_vectors(self, shared_path, task=None):
        """Attaches a shared vector database and loads any precomputed query vector for task."""
        self.db.execute('ATTACH ? AS shared', (str(shared_path),))
        self.db.execute('DROP TABLE IF EXISTS main.vectors')  # So that the name means the shared one
        if task is not None:
            row = self.db.execute('SELECT vector FROM tasks WHERE task = ?', (query_text(self.project.vectors, task),)).fetchone()
            if row:
                self.asked[task] = array('f', row[0])

    def hits(self, term, column=''):
        return self.db.execute('SELECT count(*) FROM search WHERE search MATCH ?', (f'{column}"{term}"',)).fetchone()[0]

    def weights(self, text, most):
        """The words that say most about this text, with their weight: rare in the project, frequent here."""
        weight = {}
        for term, times in Counter(w for w in words(text) if w not in STOP and len(w) > 2).items():
            found = self.hits(term) or self.db.execute('SELECT count(*) FROM history WHERE history MATCH ?', (f'"{term}"',)).fetchone()[0]
            if found:
                weight[term] = math.log(1 + self.total / found) * (1 + math.log(times))
        for term in set(words(text.strip().split('\n')[0])) & weight.keys():
            weight[term] *= W['title']
        return {t: weight[t] for t in sorted(weight, key=weight.get, reverse=True)[:most]}

    def query_vector(self, text):
        """The vector of a task, or None with a warning."""
        if text not in self.asked:
            self.asked[text] = None
            try:
                with Model(self.project, 20) as model:
                    self.asked[text] = model.embed([query_text(self.project.vectors, text)])[0]
            except NoVectors as err:
                print(f'rag: keywords only: {err}', file=sys.stderr)
        return self.asked[text]

    def near(self, text, kinds=(), sources=()):
        """{piece: how near its meaning is}, from 0 for the farthest to 1 for the nearest. Empty without vectors."""
        if not self.project.vectors or not text.strip():
            return {}
        if self.vectors is None:
            try:
                saved = dict(self.db.execute('SELECT key, vector FROM vectors'))
            except sqlite3.OperationalError as err:  # Switched on after the last index
                if 'no such table' not in str(err):
                    raise
                saved = {}
            keys = vector_texts(self.db, self.project.vectors)
            self.vectors = {piece: array('f', saved[key]) for piece, (key, _) in keys.items() if key in saved}
            if len(self.vectors) < 0.9 * self.total:  # Half of the vectors would hide the other half
                print(f'rag: keywords only: {self.total - len(self.vectors)} of {self.total} pieces have no vector yet. Make them with: rag index --wait', file=sys.stderr)
                self.vectors = {}
        query = self.query_vector(text) if self.vectors else None
        if not query:
            return {}
        about = self.db.execute('SELECT p.id, p.kind, f.source FROM pieces p JOIN files f ON f.id = p.file')
        score = {piece: dot(query, self.vectors[piece]) for piece, kind, source in about
                 if len(self.vectors.get(piece, ())) == len(query) and (not kinds or kind in kinds) and (not sources or source in sources)}
        low, high = min(score.values(), default=0), max(score.values(), default=0)
        return {piece: (value - low) / (high - low or 1) for piece, value in score.items()}

    def rank_files(self, text, kind='code'):
        """[(source, path)] of the files this task probably touches, best first."""
        weight = self.weights(text, W['terms'])
        score = Counter()
        sizes = dict(self.db.execute('SELECT file, count(*) FROM pieces GROUP BY file'))
        kinds = dict(self.db.execute('SELECT DISTINCT file, kind FROM pieces'))
        for term, value in weight.items():
            rows = self.db.execute('SELECT p.file, count(*) FROM search JOIN pieces p ON p.id = search.rowid WHERE search MATCH ? AND p.kind = ? GROUP BY p.file',
                                   (f'{{title body}}:"{term}"', kind)).fetchall()
            for file, times in rows:
                score[file] += value * times / (times + W['k'] * (1 - W['b'] + W['b'] * sizes[file] / 8))
            for (file,) in self.db.execute('SELECT DISTINCT p.file FROM search JOIN pieces p ON p.id = search.rowid WHERE search MATCH ? AND p.kind = ?', (f'path:"{term}"', kind)):
                score[file] += value * W['path']
        ids = {(s, p): i for i, s, p in self.db.execute('SELECT id, source, path FROM files')}
        name = {i: key for key, i in ids.items()}
        top = max(score.values(), default=1)
        final = Counter({f: v / top for f, v in score.items()})
        # The nearest piece of a file by meaning
        near, owner = Counter(), dict(self.db.execute('SELECT id, file FROM pieces'))
        for piece, value in self.near(text, [kind]).items():
            near[owner[piece]] = max(near[owner[piece]], value)
        for file, value in near.items():
            final[file] += W['vectors'] * value
        # Files that changed together with similar words before
        similar, changes = Counter(), Counter()
        commits = {i: (s, json.loads(f)) for i, s, f in self.db.execute('SELECT id, source, files FROM commits')}
        for source, files in commits.values():
            changes.update((source, f) for f in files)
        if commits and weight:
            query = ' OR '.join(f'"{t}"' for t in weight)
            for row, value in self.db.execute('SELECT rowid, -bm25(history) FROM history WHERE history MATCH ? ORDER BY bm25(history) LIMIT ?', (query, W['commits'])):
                source, files = commits[row]
                for f in files:
                    similar[source, f] += value / len(files) ** W['many']
        for found, share in ((similar, W['history']), (Counter({k: math.log(1 + v) for k, v in changes.items()}), W['often'])):
            top = max(found.values(), default=1) or 1
            for key, value in found.items():
                if key in ids and kinds.get(ids[key]) == kind:
                    final[ids[key]] += share * value / top
        # The best files so far bring the files that change with them, and those that import them or are imported
        seeds = {name[f]: value for f, value in final.most_common(W['seeds'])}
        together = Counter()
        for source, files in commits.values():
            present = [(source, f) for f in files if (source, f) in seeds]
            for f in files:
                for seed in present:
                    if seed != (source, f):
                        together[source, f] += seeds[seed] / len(files) / math.sqrt(changes[seed])
        linked = Counter()
        for seed, value in seeds.items():
            for other in self.linked(ids[seed]):
                linked[other] += value
        for found, share in ((together, W['together']), (linked, W['imports'])):
            top = max(found.values(), default=1) or 1
            for key, value in found.items():
                if key in ids and kinds.get(ids[key]) == kind:
                    final[ids[key]] += share * value / top
        return [name[f] for f, _ in final.most_common()]

    def linked(self, file):
        """The files that this file imports, and those that import it."""
        out = self.db.execute('SELECT f.source, f.path FROM links l JOIN files f ON f.id = l.target WHERE l.file = ?', (file,)).fetchall()
        return set(out + self.db.execute('SELECT f.source, f.path FROM links l JOIN files f ON f.id = l.file WHERE l.target = ?', (file,)).fetchall())

    def search(self, text, kinds=(), sources=(), limit=10, per_file=3):
        terms = self.weights(text, 32)
        near = self.near(text, kinds, sources) if W['piece'] else {}
        where, values = '', []
        for column, wanted in (('p.kind', kinds), ('f.source', sources)):
            if wanted:
                where += f' AND {column} IN ({",".join("?" * len(wanted))})'
                values += wanted
        score = Counter()
        if terms:
            for piece, value in self.db.execute(f'''
                    SELECT p.id, -bm25(search, 4.0, 3.0, 1.0) AS score
                    FROM search JOIN pieces p ON p.id = search.rowid JOIN files f ON f.id = p.file
                    WHERE search MATCH ?{where} ORDER BY score DESC LIMIT 400''', [' OR '.join(f'"{t}"' for t in terms), *values]):
                score[piece] = value
        if near:
            top = max(score.values(), default=1) or 1
            score = Counter({piece: value / top for piece, value in score.items()})
            for piece in sorted(near, key=near.get, reverse=True)[:400]:
                score[piece] += W['piece'] * near[piece]
        ranked = score.most_common()
        if not ranked:
            return []
        rows = {}
        for start in range(0, len(ranked), 500):
            batch = [piece for piece, _ in ranked[start:start + 500]]
            for pid, *rest in self.db.execute(
                f'SELECT p.id, f.source, f.path, p.first, p.last, p.kind, p.title, p.body FROM pieces p JOIN files f ON f.id = p.file WHERE p.id IN ({",".join("?" * len(batch))})',
                batch,
            ):
                rows[pid] = rest
        result, seen = [], Counter()
        for piece, value in ranked:
            if piece not in rows:
                continue
            hit = dict(zip(('source', 'path', 'first', 'last', 'kind', 'title', 'body', 'score'), (*rows[piece], value)))
            seen[hit['source'], hit['path']] += 1
            if seen[hit['source'], hit['path']] <= per_file:
                result.append(hit)
            if len(result) == limit:
                break
        return result

    def users_of(self, source, paths):
        """Which files use what these files export: {path: names}."""
        names = {}
        for path in paths:
            for (body,) in self.db.execute('SELECT body FROM pieces p JOIN files f ON f.id = p.file WHERE f.source = ? AND f.path = ?', (source, path)):
                for name in re.findall(r'^(?:export (?:default )?(?:async )?(?:abstract )?(?:function|class|const|enum|interface|type) |def |class )(\w{4,})', body, re.M):
                    names[name] = path
        users = {}
        for name, home in names.items():
            for path, body in self.db.execute('''SELECT f.path, p.body FROM search JOIN pieces p ON p.id = search.rowid JOIN files f ON f.id = p.file
                                                 WHERE search MATCH ? AND f.source = ? AND f.path != ?''', (f'body:"{name.lower()}"', source, home)):
                if path not in paths and re.search(rf'\b{name}\b', body):
                    users.setdefault(path, set()).add(name)
        return users


# ---- The pack

def pack(index, task, budget, changed_source=None, changed=()):
    """The best pieces for one task, never more than the budget."""
    saved_vectors = index.project.vectors
    if saved_vectors and not saved_vectors.get('pack'):
        index.project.vectors = None  # Measured: they help a search, but not a pack
    try:
        return _build_pack(index, task, budget, changed_source, changed)
    finally:
        index.project.vectors = saved_vectors


def _build_pack(index, task, budget, changed_source=None, changed=()):
    if changed:
        task += '\n' + '\n'.join(changed)
    out = ['# Context pack', '', f'Found by {"keywords and meaning" if index.near(task) else "keyword search"}. It can miss something, and a file can have changed: open the real file before you change it.', '']
    used = tokens('\n'.join(out))
    folders = {s['name']: index.project.folder(s) for s in index.project.sources}

    def add(lines, limit):
        nonlocal used
        size = tokens('\n'.join(lines))
        if used + size > limit:
            return False
        out.extend(lines)
        used += size
        return True

    if changed:
        users = index.users_of(changed_source, set(changed))
        if users:
            add(['## Files that use the changed code', ''], budget)
            for path, names in sorted(users.items(), key=lambda u: (-len(u[1]), u[0])):
                if not add([f'- {path}: {", ".join(sorted(names)[:6])}'], budget * 0.25):
                    break
            add([''], budget)

    # The map costs little and shows more files than the pieces can
    files = index.rank_files(task)
    tests = index.rank_files(task, 'test')
    for title, found in (('## Code files that fit best, best first', files[:40]), ('## Tests nearby', tests[:8])):
        if found and add([title, ''], budget):
            for source, path in found:
                add([f'- {folders[source] / path}'], budget)
            add([''], budget)

    place = {key: n for n, key in enumerate(files)}
    code = [h for h in index.search(task, kinds=['code'], limit=400) if (h['source'], h['path']) in place]
    code.sort(key=lambda h: -h['score'] / (1 + place[h['source'], h['path']] / 10))
    left = budget - used
    docs = index.search(task, kinds=['doc'], limit=12, per_file=2)
    for title, found, limit in (('## Documents and notes', docs, used + left * 0.35), ('## Code', code, budget)):
        if not found or not add([title, ''], limit):
            continue
        for hit in found:
            fence = '```' if hit['kind'] == 'code' else ''
            head = f'### {folders[hit["source"]] / hit["path"]}:{hit["first"]}-{hit["last"]}' + (f' ({hit["title"]})' if hit['title'] else '')
            add([head, fence, hit['body'], fence, ''] if fence else [head, '', hit['body'], ''], limit)
    return '\n'.join(out), used


# ---- Commands

def main():
    parser = argparse.ArgumentParser(prog='rag', description=__doc__)
    parser.add_argument('--config', default=os.environ.get('RAG_CONFIG', 'rag.json'), help='the settings of the project (default: rag.json here, or RAG_CONFIG)')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init', help='write first settings for this folder')
    p = commands.add_parser('index', help='read the project; later only what changed')
    p.add_argument('--grow', action='store_true', help='accept that the project has many more files than before')
    p.add_argument('--wait', action='store_true', help='make all vectors now, however long it takes')
    p = commands.add_parser('search', help='find pieces')
    p.add_argument('text', nargs='+')
    p.add_argument('-n', type=int, default=8)
    p.add_argument('--kind', action='append', default=[], choices=['code', 'test', 'doc'])
    p.add_argument('--source', action='append', default=[])
    p.add_argument('--full', action='store_true', help='show the whole pieces')
    p = commands.add_parser('pack', help='collect the best pieces for one task')
    p.add_argument('task', help='a file with the task, or - to read it from the input')
    p.add_argument('--budget', type=int, default=12000, help='most tokens (about 4 letters each)')
    p.add_argument('--changed', metavar='SOURCE:COMMIT', help='also show who uses what changed in this source since this commit')
    args = parser.parse_args()

    if args.command == 'init':
        file = Path(args.config)
        settings = {'name': Path.cwd().name, 'sources': [{'name': 'project', 'path': '.'}], 'skip': []}
        try:
            with open(file, 'x') as out:
                out.write(json.dumps(settings, indent=2) + '\n')
        except FileExistsError:
            raise Problem(f'{file} exists already')
        print(f'Wrote {file}. Next: rag index')
        return

    project = Project(args.config)
    if args.command == 'index':
        count = index(project, 24 * 3600 if args.wait else None, args.grow)
        print(', '.join(f'{n} {what}' for what, n in count.items()) or 'No files found. Check "sources"')
        return
    with Index(project) as found:
        if args.command == 'search':
            unknown = set(args.source) - {s['name'] for s in project.sources}
            if unknown:
                raise Problem(f'Unknown source: {", ".join(unknown)}')
            hits = found.search(' '.join(args.text), args.kind, args.source, args.n)
            folders = {s['name']: project.folder(s) for s in project.sources}
            for hit in hits:
                print(f'{folders[hit["source"]] / hit["path"]}:{hit["first"]}-{hit["last"]}  {hit["title"]}')
                if args.full:
                    print(hit['body'] + '\n')
            if not hits:
                print('Nothing found')
        else:
            task = sys.stdin.read() if args.task == '-' else Path(args.task).read_text()
            if not task.strip():
                raise Problem('The task is empty')
            source, changed = None, []
            if args.changed:
                source, _, commit = args.changed.partition(':')
                folder = next((project.folder(s) for s in project.sources if s['name'] == source), None)
                if not folder or not commit:
                    raise Problem('--changed needs SOURCE:COMMIT, with a source from the settings')
                git = subprocess.run(['git', '-C', folder, 'diff', '--name-only', '-z', '--relative', '--end-of-options', commit, '--'], capture_output=True, text=True)
                if git.returncode:
                    raise Problem(f'git: {git.stderr.strip()}')
                changed = git.stdout.split('\0')[:-1]
            print(pack(found, task, args.budget, source, changed)[0])


if __name__ == '__main__':
    try:
        main()
    except BrokenPipeError:
        sys.stderr.close()
    except (Problem, OSError, sqlite3.Error) as err:
        sys.exit(f'rag: {err}')
