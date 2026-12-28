#!/bin/bash
# Builds the tickets of a project one after another, each in a new Claude with an empty context.
# A second new Claude hunts for bugs in it, gate.sh checks the added code, and github.sh runs every test on GitHub:
# at once for a risky change, together for a few safe ones. With HUNT_GROUP, one hunt and its tests cover several tickets.
# What Claude says is not enough: the script checks for itself. See docs/MANUAL.md.
#   pipeline.sh setup      make the settings for the project in this folder
#   pipeline.sh run        build all tickets that are left
#   pipeline.sh run 5      build only the next 5
#   pipeline.sh status     what is done and what is next
#   pipeline.sh stop       stop after the ticket that is running now
# It stops by itself when a ticket is blocked or fails. Run it again: an unfinished ticket is continued first.
set -uo pipefail
KIT=$(cd "$(dirname "$0")" && pwd -P)
MAIN=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "Start this inside the git folder of your project."; exit 2; }
RUN=${PIPELINE_DIR:-$MAIN/.pipeline} # Settings, tickets, journal and logs of this project

if [ "${1:-}" = setup ]; then
  [ -e "$RUN/config.sh" ] && { echo "$RUN exists already. Nothing was changed."; exit 1; }
  mkdir -p "$RUN" && cp "$KIT/template/"* "$RUN/" || exit 1
  python3 - "$RUN/rag.json" "$MAIN" <<'PY' || exit 1
import json, sys
file, main = sys.argv[1:]
settings = json.load(open(file))
settings['sources'][0]['path'] = main + '-build'
json.dump(settings, open(file, 'w'), indent=2)
PY
  # Private to this computer: it holds logs and notes
  grep -qxF .pipeline/ "$(git rev-parse --git-path info/exclude)" 2>/dev/null || { mkdir -p "$(git rev-parse --git-path info)"; echo .pipeline/ >> "$(git rev-parse --git-path info/exclude)"; }
  for skill in solid-code bug-hunt; do
    [ -e "$MAIN/.claude/skills/$skill" ] && echo "Kept your own skill $skill" || { mkdir -p "$MAIN/.claude/skills" && cp -R "$KIT/skills/$skill" "$MAIN/.claude/skills/"; }
  done
  echo "Made $RUN and the skills in .claude/skills. Next: step 2 in $(dirname "$KIT")/docs/MANUAL.md"
  exit 0
fi
[ -f "$RUN/config.sh" ] || { echo "No settings in $RUN. Make them with: pipeline.sh setup"; exit 2; }

# The settings, see template/config.sh
BASE=main BUILD=$MAIN-build INSTALL= CHECKS=() LINT_COUNT= CODE_PATHS=(.) TEST_FILES='(^|/)(tests?|__tests__|e2e|spec)/|\.(test|spec)\.|(^|/)test_'
RISKY= BUNDLE=3 WORKFLOW=Tests HUNT_GROUP=${HUNT_GROUP:-1}
# Each session starts small: without the own plugins, skills and MCP servers of the user. They would be read again at every step
SESSION_FLAGS=(--setting-sources project,local --strict-mcp-config)
ENGINE=${ENGINE:-claude} MODEL=${MODEL:-}
BRANCHES=${BRANCHES:-feat/ticket-} NOTES=${NOTES:-$RUN} RAG_SETTINGS=${RAG_SETTINGS:-$RUN/rag.json} PACK_TOKENS=${PACK_TOKENS:-8000} TASK_CMD=${TASK_CMD:-}
. "$RUN/config.sh" || { echo "$RUN/config.sh has an error"; exit 2; }
export TEST_FILES WORKFLOW
case $ENGINE in claude|agy|auto) ;; *) echo "Unknown ENGINE '$ENGINE' in $RUN/config.sh (use claude, agy or auto)"; exit 2 ;; esac
CLAUDE=${CLAUDE_BIN:-claude} AGY=${AGY_BIN:-agy} CHOSEN=$ENGINE CLAUDE_UNTIL=${CLAUDE_UNTIL:-90}
# auto: Claude, and Antigravity while the Claude limit is used up. $RUN/claude-limit holds the time when it is new
limited() { [ "$(cat "$RUN/claude-limit" 2>/dev/null || echo 0)" -gt "$(date +%s)" ]; }
# With CLAUDE_ONLY, Claude builds the tickets it matches and does every hunt and the tests. Antigravity builds the others
split_work() { [ "$CHOSEN" = auto ] && [ -n "${CLAUDE_ONLY:-}" ]; }
for_claude() { is_test_group "$1" || echo "$1" | grep -qE "^($CLAUDE_ONLY)$"; }
pick_engine() { # [$1 what the session does]
  if [ "$CHOSEN" = auto ]; then
    ENGINE=claude
    if limited; then ENGINE=agy
    elif split_work && [ "${1:-}" = build ] && ! for_claude "$ITEM"; then ENGINE=agy; fi
  fi
  [ "$ENGINE" = agy ] && ENGINE_NAME="Antigravity${MODEL:+ ($MODEL)}" || ENGINE_NAME=Claude
}
# Reads the log $1 of a Claude session. True when the limit is reached or $CLAUDE_UNTIL percent of it are used
claude_limit() {
  [ "$CHOSEN" = auto ] && [ "$ENGINE" = claude ] || return 1
  python3 - "$1" "$CLAUDE_UNTIL" > "$RUN/claude-limit.new" <<'PY' || { rm -f "$RUN/claude-limit.new"; return 1; }
import json, re, sys, time
info, last = {}, {}
for line in open(sys.argv[1], errors='replace'):
    try: d = json.loads(line)
    except ValueError: continue
    if not isinstance(d, dict): continue
    if d.get('type') == 'rate_limit_event': info = d.get('rate_limit_info') or {}
    if d.get('type') == 'result': last = d
windows = info.get('unifiedWindows') or {info.get('rateLimitType'): info}
full = [w for w in windows.values() if w.get('status') == 'rejected' or (w.get('utilization') or 0) * 100 >= float(sys.argv[2])]
resets = [int(w['resetsAt']) for w in full if (w.get('resetsAt') or 0) > time.time()]
if resets: print(max(resets) + 60)
elif last.get('is_error') and re.search(r'hit your .*limit|usage limit', str(last.get('result'))): print(int(time.time()) + 1800)
else: sys.exit(1)
PY
  mv "$RUN/claude-limit.new" "$RUN/claude-limit"
  local why; why="the Claude limit is nearly or fully used. Antigravity goes on until $(date -r "$(cat "$RUN/claude-limit")" '+%d %b %H:%M' 2>/dev/null || date -d "@$(cat "$RUN/claude-limit")" '+%d %b %H:%M')"
  split_work && why="$why. The tickets and hunts for Claude wait meanwhile"
  journal "$why"; say "$ITEM: $why"
  [ -z "${NOTIFY:-}" ] || bash -c "$NOTIFY" _ "$ITEM: $why" >/dev/null 2>&1 || true
}
# True when Claude has a new limit today, so its work can wait
claude_soon() { split_work && limited && [ $(($(cat "$RUN/claude-limit") - $(date +%s))) -le 21600 ]; }
# Work for Claude, when nothing simpler is left to do. Not for a limit of days: then Antigravity does it
wait_for_claude() { # $1 what the session does
  claude_soon && [ -z "$AGAIN" ] || return 0
  [ "$1" != build ] || for_claude "$ITEM" || return 0
  say "$ITEM: the $1 waits for the new Claude limit"
  journal "the $1 waits for the new Claude limit"
  while limited; do
    [ ! -e "$RUN/stop" ] || { rm -f "$RUN/stop"; say "Stopped as you asked, before the $1 of $ITEM"; ITEM=; exit 0; }
    sleep "${WAIT_STEP:-30}"
  done
}
pick_engine
# Long code files are not printed whole, see read_guard.py (and agy_guard.py adds git/gh locks for agy)
GUARD=$(python3 -c 'import json, shlex, sys; print(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash|Read", "hooks": [{"type": "command", "command": "python3 " + shlex.quote(sys.argv[1])}]}]}}))' "$KIT/read_guard.py")
AGY_GUARD_DIR=$RUN/agy-guard
mkdir -p "$RUN/logs" "$RUN/results" "$RUN/to-post"
touch "$RUN/done.txt" "$RUN/untested.txt" "$RUN/unhunted.txt" "$NOTES/TICKETS.md" "$RUN/build-log.txt"

build_state() { awk -F'\t' -v id="$1" '$1==id{val=$2} END{print val}' "$RUN/build-log.txt" 2>/dev/null; }
clear_build_state() {
  local tmp; tmp=$(mktemp)
  awk -F'\t' -v id="$1" '$1!=id' "$RUN/build-log.txt" 2>/dev/null > "$tmp" && mv "$tmp" "$RUN/build-log.txt"
}
set_build_state() {
  clear_build_state "$1"
  printf '%s\t%s\n' "$1" "$2" >> "$RUN/build-log.txt"
}

items() { tr -d '\r ' < "$RUN/queue.txt" | grep -E '^([0-9]+(-[0-9]+)?|TESTS[A-Za-z0-9-]*)$'; }
# The next ticket, [$1 not this one]. While Claude is at its limit, the first one for Antigravity that comes before the
# next TESTS line and is no later part of a ticket that waits. A ticket that was begun always comes first
next() {
  local left item waiting=" " branch
  left=$(items | grep -vxFf "$RUN/done.txt" | grep -vxF "${1:-none}")
  if split_work; then
    branch=$(git -C "$BUILD" branch --show-current 2>/dev/null)
    for item in $left; do [ "$branch" = "$(branch_for "$item")" ] && [ -s "$RUN/start-of-$item" ] && { echo "$item"; return; }; done
    if limited; then
      for item in $left; do
        is_test_group "$item" && break
        if for_claude "$item"; then waiting="$waiting${item%%-*} "
        else case $waiting in *" ${item%%-*} "*) ;; *) echo "$item"; return ;; esac; fi
      done
    fi
  fi
  echo "$left" | head -1
}
say() { echo "[$(date +%H:%M)] $*"; }
ITEM=
is_test_group() { case $1 in TESTS*) return 0 ;; *) return 1 ;; esac; }
name() { is_test_group "$1" && echo "$1" || echo "#$1"; }
# Test groups are named like tickets: a branch "test/..." is impossible where a branch "test" exists
branch_for() { is_test_group "$1" && echo "${BRANCHES}tests-${1#TESTS-}" || echo "$BRANCHES$1"; }
journal() { echo "- $(date '+%d %b %Y %H:%M') | $(name "$ITEM") | $*" >> "$RUN/JOURNAL.md"; }
stop_with() { [ -n "$ITEM" ] && journal "**not finished**: $(echo "$*" | sed "s/^$ITEM:* *//")"; ITEM=; say "STOPPED: $*"; exit 1; }
add_result() { sed 1d "$RESULT" | sed '/^[[:space:]]*$/d; s/^[-* ]*/  - /' >> "$RUN/JOURNAL.md"; }
[ -f "$RUN/JOURNAL.md" ] || printf '# Ticket journal\n\nOldest first. The script writes when a ticket starts, stops and is done. The Claude that builds it adds what it finished on the way.\n\n' > "$RUN/JOURNAL.md"

case "${1:-help}" in
  status)
    echo "Done: $(grep -c . "$RUN/done.txt") of $(items | grep -c .)"
    items | while read -r i; do
      if [ -f "$RUN/gate-$i" ] && [ -e "$RUN/must-test" ]; then echo "  failed      $i"
      elif grep -qxF "$i" "$RUN/unhunted.txt"; then echo "  no hunt yet $i"
      elif grep -qxF "$i" "$RUN/done.txt"; then echo "  done        $i"
      elif [ -f "$RUN/start-of-$i" ]; then echo "  unfinished  $i"
      else echo "  -           $i"; fi
    done
    [ -e "$RUN/must-test" ] && echo "Tests failed on GitHub. The bug hunt of the next ticket repairs it, or a new one when no ticket is left"
    [ -s "$RUN/untested.txt" ] && echo "Built, tests wait for the next ones: $(tr '\n' ' ' < "$RUN/untested.txt")"
    [ -s "$RUN/testing" ] && echo "Tests run on GitHub: up to $(cut -d' ' -f1 "$RUN/testing")"
    echo "Last in the journal:"; grep '^- ' "$RUN/JOURNAL.md" | tail -3
    exit 0 ;;
  stop) touch "$RUN/stop"; echo "It will stop after the ticket that is running now."; exit 0 ;;
  run) LEFT=${2:-1000}; case $LEFT in *[!0-9]*|0) echo "Use: pipeline.sh run [number of tickets]"; exit 2 ;; esac ;;
  *) sed -n '2,/^set/p' "$0" | grep '^#' | cut -c3-; exit 2 ;;
esac

# One run at a time. The lock of a run that was killed is taken over
if ! mkdir "$RUN/lock" 2>/dev/null; then
  kill -0 "$(cat "$RUN/lock/pid" 2>/dev/null)" 2>/dev/null && stop_with "another run is still going"
  orphan=$(cat "$RUN/lock/session" 2>/dev/null) # Two at once would work in the same folder
  kill -0 "$orphan" 2>/dev/null && stop_with "the last run was killed, but its Claude is still working. Wait for its end, or stop process $orphan and its children"
fi
echo $$ > "$RUN/lock/pid"
trap 'rm -rf "$RUN/lock"' EXIT
interrupted() { [ -n "$ITEM" ] && journal "**interrupted**, continue it next time"; echo; say "Interrupted. Run it again to continue."; exit 130; }
trap interrupted INT TERM HUP
rm -f "$RUN/stop"

# The Mac must not fall asleep during a run
command -v caffeinate >/dev/null && caffeinate -i -w $$ &

if [ ! -d "$BUILD" ]; then
  # When the folder was deleted later, the new one goes on after the last finished ticket
  from=$BASE last=$(tail -1 "$RUN/done.txt")
  [ -n "$last" ] && git -C "$MAIN" show-ref -q --verify "refs/heads/$(branch_for "$last")" && from=$(branch_for "$last")
  say "Making the build folder $BUILD from $from"
  git -C "$MAIN" worktree add --detach "$BUILD" "$from" >/dev/null || stop_with "the build folder could not be made"
  rm -f "$RUN/installed"
fi
for skill in solid-code bug-hunt; do
  git -C "$MAIN" cat-file -e "$BASE:.claude/skills/$skill/SKILL.md" 2>/dev/null || stop_with "the skill $skill is not committed on $BASE. See step 3 in docs/MANUAL.md"
done
if [ -n "$INSTALL" ] && [ "$(cat "$RUN/installed" 2>/dev/null)" != "$INSTALL" ]; then
  say "Installing packages"
  (cd "$BUILD" && bash -c "$INSTALL") > "$RUN/logs/install.log" 2>&1 || stop_with "the installation failed. Log: $RUN/logs/install.log"
  echo "$INSTALL" > "$RUN/installed"
fi

last_words() { python3 -c 'import json,sys
for l in reversed(open(sys.argv[1], errors="replace").read().splitlines()):
    try: d = json.loads(l)
    except ValueError: print(l[:300]); break
    if d.get("type") == "result": print(str(d.get("result"))[:600]); break
    if d.get("event") == "result":
        r = d.get("result") or {}
        print(str(r.get("response") or r.get("error") or r.get("status") or "")[:600]); break' "$1"; }

# The context pack for a session. RAG=off builds without it, to compare
RAG=${RAG:-$(dirname "$KIT")/rag.py}
make_pack() {
  local changed_from=${1:-}
  PACK=$RUN/packs/$(basename "$RESULT" .txt).md
  mkdir -p "$RUN/packs"; rm -f "$PACK"
  [ "$RAG" != off ] || return 1
  [ -x "$RAG" ] || { journal "**search problem**: no context pack, because $RAG cannot be started"; return 1; }
  local changed=()
  [ -n "$changed_from" ] && changed=(--changed "app:$changed_from")
  # When it fails, the ticket is built without it
  ( if is_test_group "$ITEM"; then git -C "$BUILD" log -30 --format=%B; else cd "$BUILD" && for i in ${HUNT:-$ITEM}; do
      if [ -n "$TASK_CMD" ]; then ITEM="$i" bash -c "$TASK_CMD" _ "$i"; else gh issue view "$i" --json title,body --jq '.title + "\n" + .body'; fi || exit 1; done; fi > "$PACK.task" &&
    { RAG_CONFIG=$RAG_SETTINGS "$RAG" index >> "$LOG.rag" || true; } && # Without a new index, the last one is still good
    RAG_CONFIG=$RAG_SETTINGS "$RAG" pack "$PACK.task" --budget "$PACK_TOKENS" ${changed[@]+"${changed[@]}"} > "$PACK" ) 2>> "$LOG.rag" || rm -f "$PACK"
  rm -f "$PACK.task"
  # A search that works badly is easy to miss, so it goes into the journal
  grep '^rag:' "$LOG.rag" | cut -c1-400 | while read -r line; do journal "**search problem**: $line"; done
  [ -s "$PACK" ] || { journal "**search problem**: no context pack for this session. Log: $LOG.rag"; return 1; }
}

# What a session used, to see whether the script gets better
cost() {
  python3 - "$1" <<'PY'
import json, sys
agy_steps = 0
agy_result = None
for line in open(sys.argv[1], errors='replace'):
    try: d = json.loads(line)
    except ValueError: continue
    if not isinstance(d, dict): continue
    if d.get('type') == 'result':
        u = d.get('usage') or {}
        read = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
        print(f"{(d.get('duration_ms') or 0) / 60000:.0f} min, {d.get('num_turns')} turns, {read / 1e6:.1f}M tokens read", end='')
        break
    if d.get('event') == 'step_update':
        su = d.get('step_update') or {}
        if su.get('step_type') == 'agent_response' and su.get('state') == 'DONE':
            agy_steps += 1
    elif d.get('event') == 'result':
        agy_result = d.get('result') or {}
else:
    if agy_result is not None:
        u = agy_result.get('usage') or {}
        read = (u.get('input_tokens') or 0) + (u.get('cache_read_tokens') or 0)
        turns = agy_steps or agy_result.get('num_turns') or 0
        print(f"{(agy_result.get('duration_seconds') or 0) / 60:.0f} min, {turns} turns, {read / 1e6:.1f}M tokens read", end='')
PY
}

prepare_agy_guard() {
  mkdir -p "$AGY_GUARD_DIR/.agents"
  python3 - "$KIT/agy_guard.py" "$AGY_GUARD_DIR/.agents/hooks.json" <<'PY'
import json, shlex, sys
script, out = sys.argv[1:]
cfg = {
    "pipeline-guard": {
        "PreToolUse": [
            {
                "matcher": "run_command|read_file|view_file",
                "hooks": [
                    {"type": "command", "command": "python3 " + shlex.quote(script), "timeout": 10}
                ],
            }
        ]
    }
}
with open(out, 'w') as f:
    json.dump(cfg, f, indent=2)
PY
}

skill_loaded() {
  local skill=$1 log=$2
  if [ "$ENGINE" = agy ]; then
    python3 - "$skill" "$log" <<'PY'
import json, sys
skill, log = sys.argv[1:]
needle = f'skills/{skill}/SKILL.md'
for line in open(log, errors='replace'):
    try: d = json.loads(line)
    except ValueError: continue
    if not isinstance(d, dict) or d.get('event') != 'step_update':
        continue
    su = d.get('step_update') or {}
    if su.get('state') != 'DONE':
        continue
    ti = su.get('tool_info') or {}
    name = su.get('tool_name') or ti.get('name') or ''
    if name not in ('read_file', 'view_file'):
        continue
    params = ti.get('parameters') or {}
    path = str(params.get('Path') or params.get('AbsolutePath') or '')
    if needle in path:
        sys.exit(0)
sys.exit(1)
PY
  else
    grep -qE "\"name\":\"Skill\",\"input\":\{[^}]*\"$skill\"|\"file_path\":\"[^\"]*skills/$skill/SKILL.md\"" "$log"
  fi
}

agy_status_ok() {
  python3 - "$1" <<'PY'
import json, sys
status = None
for line in open(sys.argv[1], errors='replace'):
    try: d = json.loads(line)
    except ValueError: continue
    if isinstance(d, dict) and d.get('event') == 'result':
        status = (d.get('result') or {}).get('status')
sys.exit(0 if status == 'SUCCESS' else 1)
PY
}

# One new Claude. $1 instructions, $2 result file, $3 what it does, $4 skill, [$5 changed_from], [$6 required words]
session() {
  local template=$1 RESULT=$2 what=$3 skill=$4 changed_from=${5:-} required_words=${6:-} prompt code extra=
  wait_for_claude "$what"
  pick_engine "$what"
  LOG=$RUN/logs/$(basename "$RESULT" .txt)-$(date +%m%d-%H%M%S).log
  [ -f "$RESULT" ] && mv "$RESULT" "$RESULT.before"
  if [ -n "$AGAIN" ]; then
    extra="An earlier session worked on this and did not finish. Read the lines about $(name "$ITEM") in $RUN/JOURNAL.md, then look at \`git log\`, \`git status\` and $RESULT.before if it exists, and continue from there."
    [ -s "$RUN/gate-$ITEM" ] && extra="$extra The checks after your work refused it. Fix the causes in the code, not the checks, then run only the tests that failed. What failed: $(cat "$RUN/gate-$ITEM")"
  fi
  if [ "$what" != build ] && [ -s "$RUN/must-test" ] && ! cmp -s "$RUN/must-test" "$RUN/gate-$ITEM"; then
    extra="$extra An earlier test run failed. Fix the causes in the code, not the checks. What failed: $(cat "$RUN/must-test")"
  fi
  if [ "$what" = "bug hunt" ] && [ "$HUNT" != "$ITEM" ]; then
    extra="$extra
This hunt covers several tickets, built one after another and not hunted yet: $HUNT. Where the instructions say \"the ticket\", they mean each of these. The work of all of them is \`git diff $START..HEAD\`; the work of one is on its own branch, from the commit in $RUN/start-of-<ticket> to the branch $BRANCHES<ticket>. Read every ticket and its builder's notes. Go through the attacks for each ticket, then attack where they meet: what one ticket built and a later one changed. Commit every fix on the branch \`$BRANCH\`. In the report, name the ticket at each finding and at each attack; it may have 10 lines for each ticket."
  fi
  as_is() { printf %s "$1" | sed 's/[&|\\]/\\&/g'; } # A folder like R&D means something to sed
  prompt=$(sed -e "s|@NAME@|$(name "$ITEM")|g" -e "s|@ITEM@|$ITEM|g" -e "s|@BUILD@|$(as_is "$BUILD")|g" -e "s|@BRANCH@|$(as_is "$BRANCH")|g" -e "s|@NOTES@|$(as_is "$NOTES")|g" -e "s|@RUN@|$(as_is "$RUN")|g" -e "s|@RESULT@|$(as_is "$RESULT")|g" -e "s|@GROUP@|$GROUP|g" -e "s|@START@|$START|g" "$([ -f "$RUN/$template" ] && echo "$RUN/$template" || echo "$KIT/prompts/$template")")
  [ -s "$RUN/rules.md" ] && prompt="$prompt

Rules of this project. They come before the instructions above:
$(cat "$RUN/rules.md")"
  if [ "$ENGINE" = agy ]; then
    prompt="$prompt

Engine note (Antigravity):
- Load skills with read_file from .claude/skills/<name>/SKILL.md (for example .claude/skills/$skill/SKILL.md).
- Ignore any Co-Authored-By line for Claude; end each commit message with: Co-Authored-By: ${MODEL:-Gemini} <noreply@google.com>"
  fi
  make_pack "$changed_from" && extra="$extra
Start with $PACK: files, notes and code that probably matter for this ticket. It finds only about half of the files, and the real file counts, not the pack: open it before you change it.
To find where something is done, ask in a short sentence before you use grep: \`RAG_CONFIG=$RAG_SETTINGS $RAG search --kind code \"who may cancel an order\"\` (or --kind test, doc). It knows the work up to the start of this session. Use grep for an exact name that you already know."
  journal "$what $([ -n "$AGAIN" ] && echo continued || echo started) in a new $ENGINE_NAME"
  say "$ITEM: $what $([ -n "$AGAIN" ] && echo continued || echo started)"
  if [ "$ENGINE" = agy ]; then
    prepare_agy_guard
    local full_prompt agy_args=(--output-format stream-json --add-dir "$NOTES" --add-dir "$AGY_GUARD_DIR" --settings '{"toolPermission":"always-proceed"}')
    [ -z "$MODEL" ] || agy_args+=(--model "$MODEL")
    full_prompt=$(printf '%s\n\n%s\n' "$prompt" "$extra")
    (bash -c 'echo $PPID' > "$RUN/lock/session"
      cd "$BUILD" && "$AGY" "${agy_args[@]}" -p="$full_prompt"
    ) > "$LOG" 2>&1
    code=$?
    rm -f "$RUN/lock/session"
    [ $code -eq 0 ] && agy_status_ok "$LOG" || { last_words "$LOG"; stop_with "$ITEM: $ENGINE_NAME ended with an error ($code). Usage limit or network? Log: $LOG"; }
  else
    (bash -c 'echo $PPID' > "$RUN/lock/session" # This subshell lives as long as its Claude, also when the script is killed
      cd "$BUILD" && printf '%s\n\n%s\n' "$prompt" "$extra" | "$CLAUDE" -p --name "$what $ITEM" --output-format stream-json --verbose \
      --permission-mode auto --permission-prompts none --add-dir "$NOTES" \
      ${SESSION_FLAGS[@]+"${SESSION_FLAGS[@]}"} --settings "$GUARD" \
      --disallowedTools "Bash(git push *)" "Bash(git merge *)" "Bash(gh pr *)" "Bash(gh issue create *)" "Bash(gh issue edit *)" "Bash(gh issue close *)" "Bash(gh issue comment *)" \
    ) > "$LOG" 2>&1
    code=$?
    rm -f "$RUN/lock/session"
    if [ $code -ne 0 ] && claude_limit "$LOG"; then AGAIN=yes; session "$@"; return; fi # The same work, continued by Antigravity
    [ $code -eq 0 ] || { last_words "$LOG"; stop_with "$ITEM: Claude ended with an error ($code). Usage limit or network? Log: $LOG"; }
  fi
  [ -s "$RESULT" ] || { last_words "$LOG"; stop_with "$ITEM: no result was written. Log: $LOG"; }

  # The script checks for itself and does not only believe the result
  STATE=$(head -1 "$RESULT")
  sed 's/^/    /' "$RESULT"
  case $STATE in DONE|"DONE no code") ;; *) journal "**blocked**, because:"; add_result; stop_with "$ITEM is blocked. Read $RESULT" ;; esac
  skill_loaded "$skill" "$LOG" || stop_with "$ITEM: the skill $skill was not loaded, so this $what does not count"
  local word
  for word in $required_words; do
    grep -qi "$word" "$RESULT" || stop_with "$ITEM: the $what does not report \"$word\""
  done
  [ "$(git -C "$BUILD" branch --show-current)" = "$BRANCH" ] || stop_with "$ITEM: the build folder is on another branch"
  [ -z "$(git -C "$BUILD" status --porcelain)" ] || stop_with "$ITEM: not everything was committed"
  local pids=() n=0 check failed=
  for check in ${CHECKS[@]+"${CHECKS[@]}"}; do (cd "$BUILD" && bash -c "$check") >> "$LOG" 2>&1 & pids[n]=$!; n=$((n + 1)); done
  for ((n = 0; n < ${#pids[@]}; n++)); do wait "${pids[n]}" || failed="$failed ${CHECKS[n]};"; done
  [ -z "$failed" ] || stop_with "$ITEM: this check fails:$failed Log: $LOG"
  journal "$what finished ($(cost "$LOG")$([ -s "$PACK" ] && echo ", with a context pack"))"
  add_result
  claude_limit "$LOG" # The next session starts with Antigravity and is not cut off in the middle
  AGAIN=
}

# Keeps what was refused for the next Claude and for the journal
refused() { sed 's/^/    /' "$RUN/gate-$ITEM"; journal "$1 **refused**. Log: $2"; sed 's/^/  - /' "$RUN/gate-$ITEM" >> "$RUN/JOURNAL.md"; }

# The added code, and what GitHub still tested meanwhile
code_check() {
  log=$RUN/logs/$ITEM-gate-$(date +%m%d-%H%M%S).log
  if ! "$KIT/gate.sh" "$BUILD" "$START" "$log" "$(cat "$RUN/lint-of-$ITEM" 2>/dev/null)" "$LINT_COUNT" "${CODE_PATHS[@]}" > "$RUN/gate-$ITEM"; then refused "code check" "$log"; return 1; fi
  settle_tests "$log"
}

gate() {
  local log
  code_check || return 1
  if ! must_test; then
    grep -qxF "$ITEM" "$RUN/untested.txt" || echo "$ITEM" >> "$RUN/untested.txt"
    rm -f "$RUN/gate-$ITEM"; journal "code check passed. Safe change: its tests run on GitHub together with the next ones"; return 0
  fi
  if [ -e "$RUN/must-test" ] || [ "$LEFT" -eq 1 ] || [ "$(items | tail -1)" = "$ITEM" ]; then # A repair, or nothing to do meanwhile
    say "$ITEM: every test on GitHub, for$(sed 's/^/ /' "$RUN/untested.txt" | tr -d '\n') $HUNT"
    start_tests "$log"; settle_tests "$log"; return
  fi
  say "$ITEM: every test on GitHub. The next ticket starts meanwhile"
  start_tests "$log"; rm -f "$RUN/gate-$ITEM"
}

# The tests that run on GitHub while the next ticket is built. $RUN/testing holds the ticket and its commit
start_tests() {
  local sha; sha=$(git -C "$BUILD" rev-parse HEAD)
  "$KIT/github.sh" "$BUILD" "$ITEM" "$1" "$sha" start > "$RUN/gate-$ITEM" || no_answer
  echo "$ITEM $sha" > "$RUN/testing"
  : > "$RUN/untested.txt" # They are part of this work
  journal "tests started on GitHub"
}
no_answer() { local why; why=$(head -1 "$RUN/gate-$ITEM"); rm -f "$RUN/gate-$ITEM"; stop_with "$ITEM: $why"; }

# Waits for in-flight GitHub tests and settles pass/failure state
settle_tests() {
  [ -s "$RUN/testing" ] || return 0
  local tested sha code; read -r tested sha < "$RUN/testing"
  "$KIT/github.sh" "$BUILD" "$tested" "$1" "$sha" > "$RUN/gate-$ITEM"; code=$?
  [ $code -eq 2 ] && no_answer
  if [ $code -eq 0 ]; then
    rm -f "$RUN"/gate-* "$RUN/must-test"; rm -f "$RUN/testing"
    journal "every test passed on GitHub, up to $(name "$tested")"; return 0
  fi
  [ "$tested" = "$ITEM" ] || { printf '%s\n' "These tests ran on the work up to $(name "$tested"), before $(name "$ITEM"):" | cat - "$RUN/gate-$ITEM" > "$RUN/gate.new"; mv "$RUN/gate.new" "$RUN/gate-$ITEM"; }
  # must-test keeps the report until every test passes. Written before testing goes away, so that a kill loses nothing
  cp "$RUN/gate-$ITEM" "$RUN/gate.new" && mv "$RUN/gate.new" "$RUN/must-test" || stop_with "$ITEM: the failed tests could not be written down"
  rm -f "$RUN/testing"
  refused "tests on GitHub, up to $(name "$tested")," "$1"
  return 1
}

# Safe changes wait for each other, at most $BUNDLE of them. A change that could hurt a client is tested at once.
# Claude may call a change risky, but cannot call one safe that touches these files
must_test() {
  [ -e "$RUN/must-test" ] && return 0 # Something failed and is not proven to be repaired
  is_test_group "$ITEM" && return 0
  [ "$LEFT" -eq 1 ] || [ "$(items | tail -1)" = "$ITEM" ] && return 0 # Nothing comes after it that could be tested with it
  grep -qiE '^[-* ]*risk: *low' "$RUN/results/$ITEM-hunt.txt" || return 0
  local risky=${RISKY:-.}
  risky=${risky//\\|/|}
  # Without a list, everything is risky. A renamed file counts with both names. Only a clear "not found" is safe
  git -C "$BUILD" -c core.quotePath=false diff --name-only --no-renames "$START"..HEAD | grep -E "$risky" >/dev/null; [ $? -eq 1 ] || return 0
  [ $(($(grep -c . "$RUN/untested.txt") + 1)) -ge "$BUNDLE" ]
}

# One hunt for up to $HUNT_GROUP tickets that follow each other. The parts of one ticket stay together when they fit
hunt_now() {
  local waiting parts coming
  [ -e "$RUN/must-test" ] && return 0 # A repair does not wait
  [ -n "$AGAIN" ] && [ -n "$(git -C "$BUILD" status --porcelain)" ] && return 0 # A hunt that was cut off left unsaved work
  coming=$(next "$ITEM")
  [ "$LEFT" -eq 1 ] || [ -z "$coming" ] || is_test_group "$coming" && return 0
  split_work && limited && ! for_claude "$coming" && return 1 # Claude hunts later, Antigravity goes on building
  waiting=$(grep -c . "$RUN/unhunted.txt")
  [ "$waiting" -ge "$HUNT_GROUP" ] && return 0
  [ "${coming%%-*}" = "${ITEM%%-*}" ] && return 1
  parts=$(items | grep -vxFf "$RUN/done.txt" | grep -cE "^${coming%%-*}(-|$)")
  [ $((waiting + parts)) -gt "$HUNT_GROUP" ]
}

# The hunt for every ticket in unhunted.txt. They stay there until it has passed
group_hunt() {
  local own=$START
  HUNT=$(tr '\n' ' ' < "$RUN/unhunted.txt" | sed 's/ $//')
  START=$(cat "$RUN/start-of-${HUNT%% *}")
  review_and_gate
  # A repair by Antigravity does not replace the hunt by Claude
  if [ "$ENGINE" = agy ] && claude_soon; then journal "Claude still hunts in: $HUNT"; else : > "$RUN/unhunted.txt"; fi
  START=$own HUNT=$ITEM
}

review_and_gate() {
  if is_test_group "$ITEM"; then
    session tests.md "$RUN/results/$ITEM.txt" tests solid-code
    gate || { AGAIN=yes; session tests.md "$RUN/results/$ITEM.txt" tests solid-code; gate || stop_with "$ITEM: refused twice"; }
  else
    local attacks="Stranger Twice Halfway Edges Clock Untrue Before"
    session hunt.md "$RUN/results/$ITEM-hunt.txt" "bug hunt" bug-hunt "$START" "$attacks"
    # When the gate refuses, Claude gets one more try with the reasons
    gate || { AGAIN=yes; session hunt.md "$RUN/results/$ITEM-hunt.txt" "bug hunt" bug-hunt "$START" "$attacks"; gate || stop_with "$ITEM: refused twice"; }
  fi
}

while [ "$LEFT" -gt 0 ]; do
  ITEM=$(next)
  if [ -z "$ITEM" ] && [ ! -e "$RUN/must-test" ] && [ -s "$RUN/unhunted.txt" ]; then # Tickets were taken off the list meanwhile
    ITEM=$(tail -1 "$RUN/unhunted.txt") BRANCH=$(git -C "$BUILD" branch --show-current) GROUP= AGAIN= LEFT=1
    START=$(cat "$RUN/start-of-$ITEM")
    group_hunt
    break
  fi
  if [ -z "$ITEM" ] && [ -e "$RUN/must-test" ]; then
    ITEM=$(ls -1t "$RUN"/gate-* 2>/dev/null | head -1 | sed 's|.*/gate-||')
    [ -n "$ITEM" ] || ITEM=$(tail -1 "$RUN/done.txt" 2>/dev/null)
    [ -n "$ITEM" ] || stop_with "tests failed, but no ticket is left to repair"
    BRANCH=$(git -C "$BUILD" branch --show-current)
    GROUP=$(items | awk -v me="$ITEM" '$0==me{print g; exit} /^TESTS/{g=""; next} {g=g " #" $0}')
    START=$(cat "$RUN/start-of-$ITEM")
    AGAIN=yes HUNT=$ITEM
    if [ -s "$RUN/unhunted.txt" ]; then group_hunt; else review_and_gate; fi
    LEFT=$((LEFT - 1))
    ITEM=
    continue
  fi
  [ -n "$ITEM" ] || { say "All tickets in the list are done."; break; }
  [ -e "$RUN/stop" ] && { rm -f "$RUN/stop"; say "Stopped as you asked. Next: $ITEM$([ -s "$RUN/unhunted.txt" ] && echo ". Not hunted yet: $(tr '\n' ' ' < "$RUN/unhunted.txt")")"; ITEM=; break; }

  BRANCH=$(branch_for "$ITEM") HUNT=$ITEM WAITS=
  # The tickets since the TESTS line before this one
  GROUP=$(items | awk -v me="$ITEM" '$0==me{print g; exit} /^TESTS/{g=""; next} {g=g " #" $0}')

  AGAIN=
  CURRENT=$(git -C "$BUILD" branch --show-current)
  if [ "$CURRENT" = "$BRANCH" ] && [ -s "$RUN/start-of-$ITEM" ]; then
    AGAIN=yes
  else # A new branch, or a stop before the first session: start-of is written last
    [ -z "$(git -C "$BUILD" status --porcelain)" ] || stop_with "there is unsaved work in $BUILD"
    if [ "$CURRENT" != "$BRANCH" ]; then
      git -C "$BUILD" show-ref -q --verify "refs/heads/$BRANCH" && stop_with "the branch $BRANCH exists already"
      rm -f "$RUN/start-of-$ITEM" # Of an older branch with this name
      git -C "$BUILD" switch -q -c "$BRANCH" 2>/dev/null || stop_with "the branch $BRANCH could not be made"
    fi
    rm -f "$RUN/built-$ITEM"
    clear_build_state "$ITEM"
    # The newest skills and test setup, also when they changed after the first ticket
    git -C "$BUILD" merge-base --is-ancestor "$BASE" HEAD || git -C "$BUILD" merge -q --no-edit "$BASE" >/dev/null || stop_with "$BASE could not be merged into $BRANCH"
    [ -z "$LINT_COUNT" ] || (cd "$BUILD" && bash -c "$LINT_COUNT") > "$RUN/lint-of-$ITEM" 2>/dev/null
    git -C "$BUILD" rev-parse HEAD > "$RUN/start-of-$ITEM"
  fi
  START=$(cat "$RUN/start-of-$ITEM")

  if is_test_group "$ITEM"; then
    review_and_gate
  else
    if [ ! -f "$RUN/built-$ITEM" ] && [ -z "$(build_state "$ITEM")" ]; then
      session ticket.md "$RUN/results/$ITEM.txt" build solid-code
      if [ "$STATE" = DONE ] && [ "$(git -C "$BUILD" rev-parse HEAD)" = "$START" ]; then stop_with "$ITEM: it says done, but nothing was committed"; fi
      set_build_state "$ITEM" "$STATE"
    fi
    # Nothing to hunt in when a ticket changed no code
    changed=; [ "$(git -C "$BUILD" rev-parse HEAD)" = "$START" ] || changed=yes
    if [ "$HUNT_GROUP" -le 1 ] && [ ! -s "$RUN/unhunted.txt" ]; then
      [ -z "$changed" ] || review_and_gate
    else
      [ -z "$changed" ] || grep -qxF "$ITEM" "$RUN/unhunted.txt" || echo "$ITEM" >> "$RUN/unhunted.txt"
      if [ ! -s "$RUN/unhunted.txt" ]; then :
      elif hunt_now; then group_hunt
      elif [ -z "$changed" ]; then :
      elif code_check; then WAITS=yes; rm -f "$RUN/gate-$ITEM"
      else AGAIN=yes; group_hunt; fi # Refused: repaired now, not after the next tickets
    fi
  fi

  echo "$ITEM" >> "$RUN/done.txt"
  journal "**done** on \`$BRANCH\`, $(git -C "$BUILD" rev-list --count "$START"..HEAD) commits, last $(git -C "$BUILD" rev-parse --short HEAD)"
  [ -z "$WAITS" ] || journal "its bug hunt and tests come together with the next tickets. Waiting: $(tr '\n' ' ' < "$RUN/unhunted.txt")"
  LEFT=$((LEFT - 1))
  say "$ITEM: $([ -n "$WAITS" ] && echo "built, bug hunt later" || echo done). $(grep -c . "$RUN/done.txt") of $(items | grep -c .)"
  ITEM=
done

# What GitHub still tests, and safe tickets that were still waiting because the last one changed no code
LOG=$RUN/logs/rest-$(date +%m%d-%H%M%S).log
if [ -s "$RUN/testing" ]; then
  read -r ITEM _ < "$RUN/testing"
  say "Waiting for the tests on GitHub, up to $ITEM"
  settle_tests "$LOG" || stop_with "$ITEM: its tests failed. The next run repairs it. Log: $LOG"
fi
if [ -s "$RUN/untested.txt" ]; then
  ITEM=$(tail -1 "$RUN/untested.txt")
  say "Every test on GitHub, for $(tr '\n' ' ' < "$RUN/untested.txt")"
  start_tests "$LOG"; settle_tests "$LOG" || stop_with "$ITEM: its tests failed. The next run repairs it. Log: $LOG"
fi
ITEM=
[ ! -e "$RUN/must-test" ] || stop_with "tests that failed on GitHub are not repaired yet. The next run goes on with it"
