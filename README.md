# project-rag

Finds the pieces of a project that matter for one task, so an AI like Claude reads less before it starts. It works for any project: code, tickets and documents, in one or more folders.

With the [pipeline](pipeline/) it also builds a list of tickets: each in a new Claude session, with a bug hunt after it and all tests on GitHub. **Start with the [user manual](docs/MANUAL.md).**

The search itself:

- Runs on your computer only. No server, no account, no cost, no packages to install. It needs Python 3.9 or newer.
- Keyword search with SQLite, plus three signs from the project itself: which files changed for similar work before, which change together, and which import each other.

## Use it in a project

```sh
cd my-project
/path/to/project-rag/rag.py init      # writes rag.json
/path/to/project-rag/rag.py index     # the first time everything, later only what changed
/path/to/project-rag/rag.py search "a lot belongs to one workflow"
/path/to/project-rag/rag.py pack ticket.md --budget 8000
```

| Command | What it does |
| --- | --- |
| `index` | Reads the files and the git history. |
| `search` | Shows the file and lines of the best pieces. `--kind code`, `test` or `doc`, `--source`, `-n`, `--full`. |
| `pack` | One text for a task: files that fit best, tests nearby, documents and code, never above the budget. `--changed app:COMMIT` adds who uses the changed code, for a review. |

## Settings: `rag.json`

```json
{
  "name": "my-project",
  "sources": [
    { "name": "app", "path": "../my-project", "skip": ["package-lock.json"] },
    { "name": "notes", "path": "notes", "include": ["*.md"] }
  ],
  "skip": []
}
```

Paths start at the folder of `rag.json`. The file may be anywhere: use `--config` or `RAG_CONFIG`. The index is in `~/.cache/project-rag` (or `RAG_HOME`) and can be deleted at any time.

## Private data

Never read: `.env` files, key files, and every file or commit message with something that looks like a known key. This check does not know every kind of secret, so also use `skip`. The index holds copies of your texts and only your user can open it.

## How good is it?

`bench.py` measures with finished work: it goes back to the code before a commit and checks whether the ranking finds the files that the commit changed.

SpoilerAlert, 24 December 2026. The settings were chosen with 23 tickets; these are the other 23:

| Found in the first | 10 files | 25 files | 40 files |
| --- | --- | --- | --- |
| Keywords only | 16% | 34% | 39% |
| With all signs | 26% | 50% | 58% |

So a pack is a good start, not the whole answer. Whoever uses it still has to search and open the real files. The next thing to try is search by meaning.

## Tests

```sh
python3 -m unittest discover -s tests
```
