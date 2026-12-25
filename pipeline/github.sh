#!/bin/bash
# Pushes the work to a test branch, lets GitHub run every test, and prints what failed.
#   github.sh <build folder> <name> <log file> [commit]     waits for the answer
#   github.sh <build folder> <name> <log file> <commit> start   only starts the tests
# Only branches called test-run/... are pushed. Ends with 0 passed, 1 tests failed, 2 GitHub gave no answer.
set -uo pipefail
BUILD=$1 NAME=$2 LOG=$3
RUN=$(cd "$(dirname "$0")" && pwd)
cd "$BUILD" || exit 2
SHA=$(git rev-parse "${4:-HEAD}")
find_run() { gh run list --branch "test-run/$NAME" --commit "$SHA" --workflow "$WORKFLOW" --limit 1 --json databaseId --jq '.[0].databaseId // empty' 2>>"$LOG"; }

ID=$(find_run) # The same work may have been sent before a stop
if [ -z "$ID" ]; then
  git push -q origin "$SHA:refs/heads/test-run/$NAME" 2>>"$LOG" || { echo "The push to test-run/$NAME failed. See $LOG"; exit 2; }
  for _ in $(seq "${GITHUB_TRIES:-24}"); do ID=$(find_run); [ -n "$ID" ] && break; sleep "${GITHUB_WAIT:-5}"; done
fi
[ -n "$ID" ] || { echo "GitHub did not start the tests. Minutes used up? See https://github.com/settings/billing"; exit 2; }

[ "${5:-}" = start ] && exit 0

STATE=
for look in $(seq 160); do
  STATE=$(gh run view "$ID" --json status,conclusion --jq '.status + " " + (.conclusion // "")' 2>>"$LOG")
  case $STATE in
    "completed success"|"completed failure") break ;;
    completed*) [ "$look" -eq 1 ] || break # Cancelled before this call: GitHub never goes on by itself, so start it again
      gh run rerun "$ID" >> "$LOG" 2>&1 || break ;;
  esac
  sleep "${GITHUB_WAIT:-15}"
done
gh run view "$ID" --json url,jobs --jq '.url, (.jobs[] | select(.conclusion != "skipped") | .name + ": " + (.conclusion // "no result"))' >> "$LOG" 2>&1
case $STATE in
  "completed success") exit 0 ;;
  "completed failure") ;;
  *) echo "GitHub did not finish the tests ($STATE). See $LOG"; exit 2 ;;
esac

REPORTS=$(mktemp -d)
gh run download "$ID" --dir "$REPORTS" >> "$LOG" 2>&1
gh run view "$ID" --log-failed 2>/dev/null | cut -f3- | sed $'s/\x1b\\[[0-9;]*m//g' | cut -c1-300 | tail -150 > "$REPORTS/end"
FAILED=$(python3 "$RUN/report.py" "$REPORTS" "$LOG")
# No test failed, GitHub only could not download something: the failed jobs run once more, and nobody repairs what is not broken
NETWORK='failed to do request|TLS handshake timeout|i/o timeout|connection reset|Could not resolve host|toomanyrequests|Temporary failure in name resolution|502 Bad Gateway|503 Service'
if [ -z "$FAILED" ] && grep -qiE "$NETWORK" "$REPORTS/end" && [ "$(gh run view "$ID" --json attempt --jq .attempt 2>>"$LOG")" = 1 ] && gh run rerun "$ID" --failed >> "$LOG" 2>&1; then
  echo "A download failed on GitHub. The failed jobs run once more" >> "$LOG"
  rm -rf "$REPORTS"; sleep "${GITHUB_WAIT:-15}"; exec "$RUN/github.sh" "$@"
fi
# For example an error outside of every test, or a report in another format
[ -n "$FAILED" ] || FAILED="No report names a failed test. The end of the output on GitHub: $(grep '[^[:space:]]' "$REPORTS/end" | tail -40)"
echo "$FAILED"
gh run view "$ID" --json jobs --jq '.jobs[] | select(.conclusion == "failure") | "Failed job: " + .name + ", step: " + ([.steps[] | select(.conclusion == "failure") | .name] | join(", "))'
cat "$REPORTS/end" >> "$LOG"
echo "Everything that failed is in $LOG"
rm -rf "$REPORTS"
exit 1
