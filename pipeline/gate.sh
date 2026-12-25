#!/bin/bash
# The quality gate for the added code: a few seconds, on this Mac. The tests run on GitHub, see github.sh.
# The script runs it, not Claude, so nobody can talk their way past it.
#   gate.sh <build folder> <start commit> <log file> <lint warnings before> <lint command> <code folder>...
# Prints each reason for a refusal and ends with an error when there is one.
set -uo pipefail
BUILD=$1 START=$2 LOG=$3 BEFORE=$4 LINT_COUNT=$5
shift 5
cd "$BUILD" || exit 1
: > "$LOG"
git rev-parse -q --verify "$START^{commit}" >/dev/null || { echo "The start of this ticket is unknown, so its code cannot be checked"; exit 1; }
bad=0
no() { bad=1; echo "$*"; }

# 1. What was added. Tests and the test tools may write to the console
added() { [ $# -eq 0 ] || git diff -U0 "$START"..HEAD -- "$@" | grep -E '^\+[^+]' | cut -c2-; }
is_test() { echo "$1" | grep -qE "$TEST_FILES"; }
changed() { git -c core.quotePath=false diff --name-only --diff-filter=AMR "$START"..HEAD -- "$@" | grep -vE '\.(md|txt|rst|json|ya?ml|lock)$'; }
CODE=() TESTS=()
while read -r file; do [ -z "$file" ] || is_test "$file" || CODE+=(":(top,literal)$file"); done < <(changed "$@")
while read -r file; do [ -n "$file" ] && is_test "$file" && TESTS+=(":(top,literal)$file"); done < <(changed .) # Often outside of the code folders
found=$(added ${CODE[@]+"${CODE[@]}"} | grep -nE 'console\.(log|debug)\(|\bdebugger\b|@ts-(ignore|nocheck|expect-error)|(eslint|oxlint|biome)-(disable|ignore)|\bbreakpoint\(\)|# (noqa|type: ignore)|\b(TODO|FIXME|HACK|XXX)\b')
[ -z "$found" ] || no "Left-over or switched-off checks in the code: $(echo "$found" | head -3 | cut -c1-140 | tr '\n' ';')"
found=$(added ${TESTS[@]+"${TESTS[@]}"} | grep -nE '\b(describe|it|test)\.(only|skip|todo)\(|\bx(it|describe)\(|pytest\.mark\.(skip|xfail)|@unittest\.skip|\bt\.Skip\(')
[ -z "$found" ] || no "Tests switched off: $(echo "$found" | head -3 | cut -c1-140 | tr '\n' ';')"
found=$(added . | grep -cE 'AIza[0-9A-Za-z_-]{30}|sk_live_|AKIA[0-9A-Z]{16}|gh[pousr]_[0-9A-Za-z]{20}|github_pat_[0-9A-Za-z_]{20}|sk-(ant|proj)-[0-9A-Za-z_-]{20}|xox[bpas]-[0-9A-Za-z-]{10}|-----BEGIN [A-Z ]*PRIVATE')
[ "$found" = 0 ] || no "Something that looks like a real key was committed"
# Also when it was renamed to something that is no test
found=$(git -c core.quotePath=false diff --name-status --diff-filter=DR "$START"..HEAD | while IFS=$'\t' read -r _ old new; do is_test "$old" && ! is_test "$new" && echo "$old"; done)
[ -z "$found" ] || no "Test files were deleted: $(echo "$found" | tr '\n' ' ')"
found=$(git diff --name-only "$START"..HEAD | grep -E '(^|/)\.env(\.local|\.production)?$|^\.pipeline/')
[ -z "$found" ] || no "Private files were committed: $(echo "$found" | tr '\n' ' ')"

# 2. Not more lint warnings than before. The command prints one number
if [ -n "$LINT_COUNT" ]; then
  now=$(bash -c "$LINT_COUNT" 2>> "$LOG")
  echo "lint warnings: before ${BEFORE:-?}, now ${now:-?}" >> "$LOG"
  case "x$BEFORE$now" in x|*[!0-9x]*) now= ;; esac
  if [ -z "$BEFORE" ] || [ -z "$now" ]; then no "The lint check did not run"
  elif [ "$now" -gt "$BEFORE" ]; then no "The lint check has $now warnings, before it had $BEFORE"; fi
fi

exit $bad
