# project-rag

Finds the pieces of a project that matter for one task, so an AI like Claude reads less before it starts. It works for any project: code, tickets and documents, in one or more folders.

With the [pipeline](pipeline/) it also builds a list of tickets: each in a new Claude session, with a bug hunt after it and all tests on GitHub. **Start with the [user manual](docs/MANUAL.md).**

The search itself:

- Runs on your computer only. No server, no account, no cost, no packages to install. It needs Python 3.9 or newer.
- Keyword search with SQLite, plus three signs from the project itself: which files changed for similar work before, which change together, and which import each other.
- Search by meaning can be added. It is off by default, see below.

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
| `index` | Reads the files and the git history. `--wait` makes all vectors at once. |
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

## Search by meaning (optional)

A small model turns each piece into a list of numbers, a vector. Texts about the same thing get vectors that are near each other, also when they use other words. The ranking adds this nearness to the keywords and the other signs.

You need two files on your computer: `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp) and an embedding model as `.gguf`. Add this to `rag.json`, then run `rag.py index --wait` once:

```json
"vectors": {
  "server": "/path/to/llama-server",
  "model": "/path/to/CodeRankEmbed-f16.gguf",
  "query": "Represent this query for searching relevant code: "
}
```

- `query` is the text that the model wants before a question. `pooling` is only for models that need it. `seconds` is the most time that one `index` spends on vectors (60); the next one goes on where it stopped.
- The model starts when it is needed and ends right after. It listens on a private socket file, not on a network port. Nothing leaves your computer.
- The vectors are in the index, saved by content and model name. Only new text is embedded. Text that is removed also loses its vectors. A file with a key is never embedded. Give another model another file name.
- When the model is missing, fails or is slow, or less than 90% of the pieces have a vector, there is one warning and the search uses keywords only.
- To switch it off, remove `vectors` from `rag.json`. The next `index` deletes the vectors.

The measured model is [CodeRankEmbed](https://huggingface.co/nomic-ai/CodeRankEmbed) (137 million parameters, MIT licence). Its maker has no `.gguf`, so make it with the script of llama.cpp:

```sh
python convert_hf_to_gguf.py CodeRankEmbed --outtype f16 --outfile CodeRankEmbed-f16.gguf
```

## Private data

An update is refused, and the last index stays, when it brings more new files than the project had (and more than 1,000), or more than 200 exact copies of files that are still there. Usually an old copy of the project lies in a folder: add it to `skip`. If the files belong there, run `rag index --grow`.

Never read: `.env` files, key files, and every file or commit message with something that looks like a known key. This check does not know every kind of secret, so also use `skip`. The index holds copies of your texts and only your user can open it.

## How good is it?

`bench.py` measures with finished work: it goes back to the code before a commit and checks whether the ranking finds the files that the commit changed.

SpoilerAlert, 24 December 2026. The settings were chosen with 23 tickets; these are the other 23:

| Found in the first | 10 files | 25 files | 40 files |
| --- | --- | --- | --- |
| Keywords only | 16% | 34% | 39% |
| With all signs | 26% | 50% | 58% |

So a pack is a good start, not the whole answer. Whoever uses it still has to search and open the real files.

### Does search by meaning help?

The same 23 tickets. The weights were chosen with the other 23, and this half was measured once:

| Changed files found in | Without vectors | With vectors | Tickets better / worse / equal |
| --- | --- | --- | --- |
| the first 10 files | 26% | 30% | 7 / 4 / 12 |
| the first 25 files | 50% | 50% | 5 / 3 / 15 |
| the first 40 files | 58% | 63% | 10 / 4 / 9 |
| the first 10 files of `search --kind code` | 12% | 24% | 16 / 1 / 6 |
| the first 25 files of `search --kind code` | 24% | 41% | 14 / 1 / 8 |
| the code in a pack of 12,000 tokens | 20% | 20% | 4 / 9 / 10 |

- **`pack`: no proven gain.** The differences in the file list are so small that they can be chance, and the code in the pack did not get better.
- **`search`: a clear gain.** It finds about twice as many of the files. `search` has only the keywords, `pack` also has the git history and the imports, and these already find most of what the vectors find.

So vectors are off by default. Switched on, they serve only `search`; `"pack": true` inside `vectors` uses them for `pack` too.

What it costs, on a Mac with M4 and 16 GB that was also doing other work, for 874 files in 4,251 pieces:

| | Without vectors | With vectors |
| --- | --- | --- |
| Index everything | 1 second | 8 minutes |
| Index 5 changed files | below 1 second | 3 seconds, once 11 |
| One pack | 0.1 seconds | 0.4 seconds |
| Size of the index | 23 MB | 40 MB |
| Memory of the model, only while it runs | none | 420 MB |

Qwen3-Embedding-0.6B was tried only for its costs: 1.7 GB of memory and 3 times slower. Whether it finds more was not measured.

To measure again: `BENCH_VECTORS='{"server": ..., "model": ..., "query": ...}' python3 bench.py ...` with the settings `'{"vectors": 0, "piece": 0}' '{}'`.

## Tests

```sh
python3 -m unittest discover -s tests
```
