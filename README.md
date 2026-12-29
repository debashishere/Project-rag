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
/path/to/project-rag/rag.py search "where user permissions are checked"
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

Measured on a real TypeScript monorepo, 24 December 2026. The settings were chosen with 23 tickets; these are the other 23:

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

## Full pipeline setup (build, hunt, gate, GitHub tests)

`pipeline/pipeline.sh` automates a queue of tickets end to end in a separate build checkout (`$MAIN-build`) so your main working tree stays untouched. Each ticket runs on its own branch (`feat/ticket-<id>`), never merges into `BASE`, and only pushes `test-run/...` branches to GitHub.

```mermaid
flowchart LR
  Q["queue.txt"] --> P["1. RAG Pack\n(rag.py index + pack)"]
  P --> B["2. Build Session\n(solid-code + read_guard.py)"]
  B --> H["3. Bug Hunt Session\n(bug-hunt + read_guard.py)"]
  H --> G["4. Code Gate\n(gate.sh + CHECKS + lint)"]
  G --> T["5. GitHub Tests\n(github.sh + report.py)"]
  T -->|pass| D["done"]
  T -->|fail| H
```

### Quick setup

```sh
cd my-project
/path/to/project-rag/pipeline/pipeline.sh setup   # creates .pipeline/ and copies skills to .claude/skills/
# 1. Edit .pipeline/config.sh (BASE, INSTALL, CHECKS, CODE_PATHS, RISKY, WORKFLOW, ENGINE, ...)
# 2. Copy pipeline/tests-workflow.example.yml to .github/workflows/tests.yml and commit skills + workflow on BASE
# 3. Add issue numbers (or TESTS-1 items) to .pipeline/queue.txt
/path/to/project-rag/pipeline/pipeline.sh run 1   # test one ticket first
/path/to/project-rag/pipeline/pipeline.sh run 5   # build next 5 tickets
/path/to/project-rag/pipeline/pipeline.sh status  # progress & in-flight GitHub runs
/path/to/project-rag/pipeline/pipeline.sh stop    # stop cleanly after current ticket
```

### Pipeline components

| File | Role |
| --- | --- |
| `pipeline/pipeline.sh` | Orchestrates the queue, manages per-ticket branches, handles resume after stops/errors, keeps macOS awake (`caffeinate`), and writes `.pipeline/JOURNAL.md`. |
| `pipeline/read_guard.py` | `PreToolUse` hook on `Read`/`Bash`. Blocks printing more than **250 lines** of a code file at once (`cat`, `sed -n`, `Read`) and returns a symbol outline with line numbers instead. |
| `pipeline/agy_guard.py` | Adds git/`gh` command locks when running with the Antigravity (`agy`) engine. |
| `pipeline/gate.sh` | Fast local quality check on added lines: blocks leftover `console.log`/`debugger`, `TODO`/`FIXME`/`HACK`/`XXX`, `@ts-ignore`/`eslint-disable`, skipped tests (`.skip`/`.only`/`xit`), deleted/renamed test files, secrets/keys, `.env`/`.pipeline/` commits, and lint-warning regressions (`LINT_COUNT`). |
| `pipeline/github.sh` | Pushes the commit SHA to `test-run/...`, waits for GitHub Actions (`WORKFLOW`), retries once automatically on transient network/download failures, and downloads test artifacts. |
| `pipeline/report.py` | Parses Jest/Vitest JSON and JUnit XML reports from GitHub Actions into concise failure summaries for the next repair session. |
| `pipeline/skills/solid-code/` | Build skill (enforces minimal owner reuse, edge-case checklist before coding, and lessons learned). |
| `pipeline/skills/bug-hunt/` | Adversarial review skill run in a fresh context (attacks Stranger, Twice, Halfway, Edges, Clock, and Untrue failure modes). |

### Key `config.sh` settings

| Setting | Default | Purpose |
| --- | --- | --- |
| `BASE` / `BUILD` | `main` / `$MAIN-build` | Starting branch and isolated build folder. |
| `INSTALL` / `CHECKS` | — / `()` | Package install command and fast checks run after each session (e.g., `('npx tsc --noEmit')`). |
| `LINT_COUNT` | `''` | Command printing total lint warning count; tickets may not increase it. |
| `CODE_PATHS` | `(.)` | Directories checked by `gate.sh` for leftover logging/suppressions. |
| `RISKY` / `BUNDLE` | `''` / `3` | Regex for risky files tested immediately; safe tickets are batched up to `BUNDLE` at once. |
| `HUNT_GROUP` | `1` | How many consecutive tickets share one bug hunt (`1` = dedicated hunt per ticket). |
| `ENGINE` / `CLAUDE_UNTIL` | `claude` / `90` | `claude`, `agy` (Antigravity), or `auto` (switches from Claude to Antigravity at `CLAUDE_UNTIL`% limit). |
| `CLAUDE_ONLY` / `MODEL` / `NOTIFY` | — | Optional ticket regex reserved for Claude (also runs hunts/tests), `agy` model selector, and notification command on engine fallback. |
| `PACK_TOKENS` / `RAG_SETTINGS` | `8000` / `.pipeline/rag.json` | Token budget and RAG config path per session. |
| `SESSION_FLAGS` | `--setting-sources project,local --strict-mcp-config` | Starts Claude without personal plugins, skills, or MCP servers so they are not re-sent on every turn. |
| `WORKFLOW` | `Tests` | GitHub Actions workflow `name:` triggered on `test-run/**`. |

## Tools & stack used (measured runs)

| Layer | Tool / Model | Notes |
| --- | --- | --- |
| Retrieval & indexing | Python 3.9+, SQLite | Zero external dependencies; keywords + git history + co-changes + imports. |
| Local embeddings (evaluated, disabled) | `llama-server` (`llama.cpp`) + `CodeRankEmbed-f16.gguf` (137M, MIT) | Local socket, `$0` API fees, 420 MB active RAM. `Qwen3-Embedding-0.6B` also cost-checked (1.7 GB RAM, 3× slower). |
| Primary coding engine | Claude Code CLI (`claude-opus-5-6`) | Used for the 136 logged sessions with USD/duration metrics (Dec 24–28, 2026). |
| Secondary / fallback engine | Antigravity CLI (`agy`) | Integrated for `ENGINE=agy` / `ENGINE=auto` fallback and `CLAUDE_ONLY` split work (with `agy_guard.py`). |
| CI & test reporting | GitHub CLI (`gh`) + GitHub Actions | Sharded Jest/Vitest JSON & JUnit XML reports parsed by `report.py`. |
| Target project measured | Private TypeScript monorepo | 874 files / 4,251 pieces in the `README` benchmark (Dec 24); up to ~1,800 indexed files later. |
| Hardware | Apple M4 Mac, 16 GB RAM | Shared with normal development work. |

## Pipeline output & measured costs

Aggregated directly from **136 Claude Code JSON session logs** on a real TypeScript monorepo (Dec 24–28, 2026; `claude-opus-5-6`, API list price). *(36 newer logs from Dec 28–29 used a runner format without USD fields and are excluded from dollar totals.)*

| Metric | Measured Result |
| --- | --- |
| Total logged sessions / tickets | **136 sessions** across **52 tickets** (67 build, 69 hunt) |
| Total Claude API list-price cost | **$278.36** (`$2.05`/session, `$5.35`/ticket) |
| Total wall-clock / API time | **987.3 min (16.5 hr)** wall · **567.9 min (9.5 hr)** API |
| Total tokens | **278.0M read** (259.4M cache read, 18.7M cache write) + **3.69M output** |
| Vector-enabled era (Dec 24–27) | **$193.08** across 85 sessions / 36 tickets (`$0` embedding API fees) |
| Vectors permanently off (Dec 27–28) | **$55.82** across 28 sessions / 15 tickets |
| Errored / retried sessions | **$26.79** across 34 sessions (**107.6 min / 1.8 hr**) |
| Pre-session RAG wait (excludes pauses >3 min) | **12.7s med / 18.4s avg** with vectors (`25.5 min`, n=83) vs **5.0s med / 5.4s avg** without (`4.3 min`, n=48) — **2.6× med / 3.4× avg slower** |
| Session context breakdown (11-session sample) | **75%** raw code reads (`cat`/`sed`/`grep`), **16%** own edits, **3%** RAG context pack |

### Impact of the 250-line read guard (`pipeline/read_guard.py`)

Measured across clean tickets (excluding errored sessions):

| Per ticket | Before read guard (6 tickets) | After read guard (15 tickets) | Change |
| --- | --- | --- | --- |
| Cost (avg / median) | **$6.85** / $6.98 | **$4.23** / $4.18 | **−38%** |
| Wall-clock time (avg / median) | **22.7 min** / 22.6 min | **13.3 min** / 13.4 min | **−41%** |
| Tokens read (avg) | **6.4M** | **4.0M** | **−38%** |
| Peak session context (median, build / hunt) | **278k** / 218k | **180k** / 144k | **−35%** / −34% |

*(Important distinction: the 41% speedup and 38% cost drop came from **blocking raw full-file reads** with `read_guard.py`, not from turning off vector search. Turning off vectors removed the 2.6×–3.4× pre-session RAG wait and the 480× full-index slowdown.)*

In the measured project, vector search was **permanently disabled on 27 Dec 2026** (and blocked in its `config.sh`). In the separate 8k-token benchmark sweep (`bench.py`, 24 tickets), packed code recall was flat with vs. without vectors (`14%` vs `14%` on `tune`; `3%` vs `3%` on `check`), and doc search on `tune` was higher **without** vectors (`68%` vs `54%` top-25).

## What to do for better efficiency

1. **Use deterministic repo signals first.** Run `rag.py index` and `rag.py pack` with SQLite keywords, git history, co-changes, and imports only. On 23 held-out tickets, those signals lifted recall from `16% / 34% / 39%` to `26% / 50% / 58%` in under 1 second of indexing.
2. **Enforce a read guard (`read_guard.py`).** Raw file reads (`cat`, `sed`, `Read`) accounted for **75%** of session context. Returning a 250-line outline with line numbers cut both cost and ticket time by ~40%.
3. **Start every session small.** Keep `SESSION_FLAGS=(--setting-sources project,local --strict-mcp-config)` so personal plugins, skills, and MCP servers are not re-read on every turn.
4. **Use a fresh context for bug hunts.** Running `bug-hunt` in a separate session after `solid-code` catches real concurrency, data-leak, and state bugs without dragging the build transcript along.
5. **Offload full test suites to GitHub Actions.** Use `RISKY` to test critical paths immediately and batch safe tickets with `BUNDLE=3`, while local `CHECKS` stay fast (types only).
6. **Add a proper `skip` list.** Exclude generated files, lockfiles, scratch folders, and duplicate checkouts so the index stays small and fast.
7. **Benchmark before keeping vectors.** If you only use bare `rag.py search --kind code` (without git/import ranking), vectors doubled top-10 recall (`12% → 24%`). Only turn them on if your own `bench.py` run proves a gain in `pack`.
8. **Explore structural alternatives.** Related open-source tools tackle the same problem without heavy embeddings: [Aider Repo Map](https://github.com/Aider-AI/aider) (Tree-sitter + PageRank), [Serena](https://github.com/oraios/serena) (LSP symbol tools over MCP), and [ast-outline](https://github.com/ast-outline/ast-outline) (Tree-sitter file/symbol skeletons).

## What NOT to do (worst efficiency)

1. **Do not blindly enable vector search for `pack`.** In our held-out benchmark, packed code stayed at `20% → 20%` (4 tickets better, **9 worse**, 10 tied), full indexing jumped `1s → 8 min` (**480× slower**), `pack` slowed `0.1s → 0.4s` (**4× slower**), and pre-session wait jumped `5.0s → 12.7s` median.
2. **Do not let coding agents read whole code files unrestricted.** Dumping 500–2,000-line files into context is the fastest way to burn tokens (`$6.85` vs `$4.23`/ticket) and double ticket duration (`22.7` vs `13.3` min).
3. **Do not let duplicate or giant directories flood the index.** Before the flood guard was added, **114,994 pieces** hit the vector queue, repeatedly timing out with `rag: vectors: the model is too slow` and leaving `107k+` pieces unembedded.
4. **Do not skip `gate.sh` or rely on agent self-reports.** Scripts verify added code, test counts, keys, and lint warnings deterministically so regressions cannot slip past a confident summary.
5. **Do not conflate read-guard savings with disabling vectors.** Measure one change at a time (`bench.py` for retrieval, `JOURNAL.md` / JSON logs for session cost and latency).
6. **Do not run full slow test suites locally inside every agent turn.** It stalls sessions and burns context on runner logs; push to `test-run/...` and feed only `report.py`'s failure summary back when a run fails.

## How to get the best output from the pipeline

- **Write clear tickets with acceptance criteria.** Ambiguous tickets force sessions to block or guess; reserve `CLAUDE_ONLY` for high-risk or tricky tickets when using `ENGINE=auto`.
- **Keep `TESTS-N` items in `queue.txt`** every ~10 tickets so missing tests are backfilled systematically.
- **Tune in small batches.** Review `.pipeline/JOURNAL.md` and decision notes in `.pipeline/results/`, update `.pipeline/rules.md` and `solid-code/LESSONS.md`, then run the next batch.
- **Re-run `bench.py` on your own repo.** Open an issue or PR to challenge the methodology, share measurements from other languages/repo sizes, or propose improvements (e.g., Tree-sitter outlines, LSP symbol tools, better chunking).

## Tests

```sh
python3 -m unittest discover -s tests
```
