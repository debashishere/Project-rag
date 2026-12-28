# User manual

This project helps Claude build a list of tickets in your project, one after another, while you do something else. You can plug it into any git project on GitHub.

It has two parts. You can use the first one alone.

| Part | What it does |
| --- | --- |
| **RAG** (`rag.py`) | Knows all your code, tickets and documents, and gives Claude only the pieces that matter for one ticket. |
| **Pipeline** (`pipeline/pipeline.sh`) | Builds each ticket in a new Claude session, hunts for bugs, and lets GitHub run the tests. |

## When to use it

- You have several tickets with clear acceptance criteria, and want them built in order.
- The project is so big that Claude spends much of its time finding the right files.
- Your tests are slow, and GitHub should run them and not your computer.
- You want the same quality rules for every ticket, checked by a script.

It is not for tickets that still need a decision, a design talk or a login that only you have. Claude stops at such a ticket and says why.

## What happens to a ticket

1. **Pack.** The RAG collects the code, notes and documents that fit the ticket.
2. **Build.** A new Claude with an empty context builds it, with the skill `solid-code`.
3. **Bug hunt.** A second new Claude attacks the work with the skill `bug-hunt`, and fixes what it can prove.
4. **Code check.** A script looks at the added code: leftover logging, TODO, switched-off tests, deleted tests, keys, new lint warnings.
5. **Tests on GitHub.** The work is pushed to a branch `test-run/...`. A risky ticket is tested at once, safe ones together, up to three. The next ticket starts meanwhile, so nobody waits.
6. **Failed?** Claude gets the report and one more try, as part of the ticket it is working on by then. If that fails too, the pipeline stops and tells you.

So "done" in the list can mean "built, tests still running". `pipeline.sh status` shows it, and a run never ends before the last tests have answered.

Every ticket gets its own branch `feat/ticket-<number>` (`feat/ticket-tests-<suffix>` for `TESTS-*` items), on top of the one before. If `BASE` moves ahead, new branches merge `BASE` so updated skills and workflows stay available; nothing is merged back into `BASE`, and only `test-run/...` branches are pushed. You decide what goes into your main branch.

## What you need

- macOS or Linux with `git`, `python3` (3.9 or newer) and `bash`
- [Claude Code](https://claude.com/claude-code), signed in: `claude`
- The GitHub program, signed in: `gh auth login`
- A project on GitHub whose tests can run in GitHub Actions

Private repositories have a monthly limit of free test minutes. When it is used up, the pipeline stops with "GitHub did not start the tests".

## Set up a new project

Below, `KIT` is the folder of this project, for example `~/Documents/project-rag`.

**Step 1. Make the settings.**

```sh
cd my-project
KIT/pipeline/pipeline.sh setup
```

This makes the folder `.pipeline` (private, git ignores it) and puts the two skills into `.claude/skills`.

**Step 2. Fill in `.pipeline/config.sh`.** Every line is explained there. The important ones:

| Setting | Meaning | Example |
| --- | --- | --- |
| `BASE` | The branch to start from | `main` |
| `INSTALL` | Installs the packages | `npm ci` |
| `CHECKS` | Fast checks after each session | `('npx tsc --noEmit')` |
| `CODE_PATHS` | Where the code is | `(src)` |
| `RISKY` | Files where a mistake hurts a client (extended regex) | `'payment\|auth\|^src/models/'` |
| `HUNT_GROUP` | So many tickets share one bug hunt and its tests (1: each has its own). The parts of one ticket stay together when they fit, and a `TESTS` line ends a group | `5` |
| `CLAUDE_ONLY` | Only with `ENGINE=auto`: the tickets that only Claude builds, for example money and access. Claude also does every bug hunt and the tests; Antigravity builds the others. At the Claude limit, the simple tickets go first. A limit of more than six hours does not stop the work | `12\|40-.*` |
| `WORKFLOW` | Name of the test workflow on GitHub | `Tests` |

Write into `.pipeline/rules.md` what Claude must know: how to start test services, what it must never touch. In `.claude/skills/solid-code/SKILL.md`, fill in the table "Owners" when you can.

**Small contexts.** Printed code fills most of a session's context. So a session starts without your own plugins, skills and MCP servers, and it cannot print more than 250 lines of a code file at once: it gets the outline with line numbers instead (`pipeline/read_guard.py`). If your tickets need a plugin or an MCP server, set `SESSION_FLAGS=()` in `.pipeline/config.sh`.

Optional overrides in `.pipeline/config.sh` or environment variables: `ENGINE` (`claude`, `agy`, or `auto`: Claude until `CLAUDE_UNTIL` percent of its limit are used, default 90, then Antigravity until the limit is new; default `claude`), `MODEL` (optional model name for `agy`, e.g. `gemini-helium-high`), `BRANCHES` (branch prefix, default `feat/ticket-`), `NOTES` (folder for `TICKETS.md`, default `.pipeline`), `RAG_SETTINGS` (default `.pipeline/rag.json`), `PACK_TOKENS` (default `8000`), `TASK_CMD` (command that prints the ticket text for `$1`/`$ITEM` instead of `gh issue view`), `PIPELINE_DIR` (settings folder, default `.pipeline`), `RAG` (path to `rag.py`, or `off`), `CLAUDE_BIN` (Claude CLI binary), and `AGY_BIN` (Antigravity CLI binary). Split ticket numbers like `12-01` are allowed in `queue.txt`. To customize session prompts for one project, place `ticket.md`, `hunt.md`, or `tests.md` in `.pipeline/`.

**Step 3. Let GitHub run the tests.** Copy `KIT/pipeline/tests-workflow.example.yml` to `.github/workflows/tests.yml` and change the commands to yours. If you already have a workflow, add the `push` part for `test-run/**` and the step that uploads the report. Then commit the workflow and the skills on your `BASE` branch.

**Step 4. Write the list.** Put the numbers of the GitHub issues into `.pipeline/queue.txt`, one per line, in the order to build:

```
12
15
16
TESTS-1
```

`TESTS-1` is a session that writes the missing tests for the tickets above it. About every ten tickets is a good rhythm.

**Step 5. Try it with one ticket.**

```sh
KIT/pipeline/pipeline.sh run 1
```

Read the result before you let it build more.

## Every day

| You want | Command |
| --- | --- |
| Build the next 5 tickets, each in a new session | `pipeline.sh run 5` |
| Build all that are left | `pipeline.sh run` |
| See what is done and what is next | `pipeline.sh status` |
| Stop after the ticket that is running | `pipeline.sh stop` |
| Stop now | Ctrl+C. Nothing is lost |
| Go on after any stop | `pipeline.sh run`. It continues the unfinished ticket first |

Tickets are built one after another and not at the same time, because each one stands on the work of the one before.

Five at a time is a good size: read the results, improve the rules, then start the next five. On macOS, `pipeline.sh run` uses `caffeinate` so the Mac stays awake until the run finishes.

**Where to look**

| File in `.pipeline` | What it tells |
| --- | --- |
| `JOURNAL.md` | Everything that happened, with minutes and tokens of each session |
| `results/12.txt`, `results/12-hunt.txt` | What was built, and which bugs were found |
| `TICKETS.md` | Notes for later tickets, and choices Claude made |
| `to-post/` | Texts that Claude wants to put on GitHub. You decide |
| `logs/` | Full logs, only for finding a fault |

Look for "Please confirm" in the results: there Claude had to choose a rule that the ticket did not give.

## When it stops

| Message | What to do |
| --- | --- |
| `is blocked` | Read the named result file. Mostly a decision or a permission is missing. Change the ticket, then `run` |
| `**search problem**` in the journal | The search works without vectors, with the last index, or not at all. The line says why. Building goes on, but repair it before the next run |
| `its tests failed` | The last tests of a run failed. The next `run` repairs it, in the bug hunt of the next ticket, or in a new one when no ticket is left |
| `are not repaired yet` | The same, and the last tickets changed no code. `run` again |
| `refused twice` | The tests or the code check failed two times. The journal names the reasons |
| `GitHub did not start the tests` | Check the Actions tab, your free minutes, and that the workflow is on the `BASE` branch with `test-run/**` |
| `Claude ended with an error` | Usage limit or network. Wait, then `run` |
| `the skill ... is not committed` | Step 3 is missing |
| `the skill ... was not loaded` | Claude did not follow the process. `run` again |
| `this check fails` | One of your `CHECKS`. The log has the reason |
| `its Claude is still working` | The last run was killed hard, but its session goes on. Wait for its end, then `run` |
| `another run is still going` | Only one run for each project at a time |

## Use only the RAG

```sh
cd my-project
KIT/rag.py init
KIT/rag.py index
KIT/rag.py search "who may cancel an order"
KIT/rag.py pack ticket.md
```

The README explains the settings and how well the search works. A pack is a start, not the whole answer: measured on one project, the first 40 files held 58% of the files a ticket changed.

## Several projects

Each project has its own `.pipeline` folder, list, journal and index. They never mix. Two projects can run at the same time, but they share your Claude usage and the memory of your computer.

To get a newer version of this kit: `git pull` in `KIT`, not while a pipeline is running.

## Safety

- The sessions work without asking you. They cannot push, merge or change issues with the usual commands, and the rules forbid it. This is a guard, not a wall: do not give them access to production systems.
- The pipeline itself pushes your code to `test-run/...` in your own repository. So the code is visible to everyone who can see that repository.
- Claude Code sends what it reads to Anthropic, as in every session. The RAG itself sends nothing.
- `.env` files and texts with known keys never enter the index.
- A script can check that work was done, not that it is right. Read the changes before you merge them.

## What is not proven yet

- It was made from the pipeline of one real project (TypeScript, 24 December 2026). As a separate kit it was tested only with an invented project and stand-ins for Claude and GitHub.
- Python and other languages should work through your own commands and JUnit reports, but no real project used them yet.
- That packs make tickets faster is measured only from now on, in the journal.
