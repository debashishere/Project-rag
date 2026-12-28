"""Runs the real scripts on an invented project, with a stand-in for Claude and for GitHub."""
import json, os, subprocess, tempfile, time, unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent / 'pipeline'

CLAUDE = r'''#!/bin/bash
# Does what FAKE says for this ticket and session
prompt=$(cat); result=$(echo "$prompt" | grep -oE '/[^ ]*/results/[A-Za-z0-9-]+\.txt' | head -1)
kind=build skill=solid-code; case $result in *-hunt.txt) kind=hunt skill=bug-hunt ;; esac
n=$(basename "$result" .txt); n=${n%-hunt}
echo "$kind $n" >> "$T/calls"; echo "$prompt" > "$T/prompt-$kind-$n"
echo "$prompt" | grep -oE '@[A-Z]+@' >> "$T/left-over"
does=$(echo " $FAKE " | grep -oE " $n:$kind:[a-z]+" | cut -d: -f3)
[ "$does" = crash ] && exit 1
[ "$does" = unskilled ] || echo '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Skill","input":{"skill":"'$skill'"}}]}}'
[ "$does" = silent ] && exit 0
file=src/page.js; [ "$does" = risky ] && file=src/payment.js
[ "$does" = todo ] && [ ! -e "$T/did-todo" ] && { touch "$T/did-todo"; echo '// TODO later' >> src/page.js; }
[ "$does" = nocode ] || { echo "// $kind $n" >> $file; git add -A; git commit -qm "$kind $n"; }
[ "$does" = dirty ] && echo x > src/forgotten.js
{ case $does in blocked) echo BLOCKED ;; nocode) echo DONE no code ;; *) echo DONE ;; esac
  [ $kind = hunt ] && echo "Risk: low" && printf '%s: tried\n' Stranger Twice Halfway Edges Clock Untrue Before; } > "$result"
echo '{"type":"result","duration_ms":60000,"num_turns":3,"usage":{"input_tokens":5}}'
'''

GH = r'''#!/bin/bash
# GitHub: GH_FAILS says how many test runs fail, GH_OFF that none starts
case "$1 $2" in
  "issue view") echo "Ticket $3 about the page" ;;
  "run list") [ -n "${GH_OFF:-}" ] || ! git ls-remote --exit-code origin "refs/heads/$4" | grep -q "$6" || echo 7 ;;
  "run view") case "$*" in
      *attempt*) [ -e "$T/rerun" ] && echo 2 || echo 1 ;;
      *--log-failed*) [ -z "${GH_NETWORK:-}" ] || printf 'tests\tRun\t%s\n' "docker: failed to do request: Get https://example.test"; printf 'tests\tRun\t%s\n' "Unhandled Errors" "TypeError: boom" ;;
      *status,conclusion*) [ -n "${GH_CANCELLED:-}" ] && [ ! -e "$T/rerun" ] && { [ -e "$T/looked" ] && echo "completed cancelled" || echo "in_progress "; touch "$T/looked"; exit; }; echo "test run" >> "$T/calls"; [ "$(grep -c 'test run' "$T/calls")" -le "${GH_FAILS:-0}" ] && echo "completed failure" || echo "completed success" ;;
      *) echo "Failed job: tests" ;; esac ;;
  "run rerun") touch "$T/rerun"; echo "$*" >> "$T/reruns" ;;
  "run download") [ -z "${GH_NETWORK:-}" ] || exit 1; [ -n "${GH_GREEN_REPORT:-}" ] && { echo '{"success":false,"testResults":[{"name":"a","status":"passed","assertionResults":[]}]}' > "$5/report.json"; exit; }
    echo '<testsuite><testcase classname="page" name="opens"><failure message="button is gone"/></testcase></testsuite>' > "$5/report.xml" ;;
esac
'''

AGY = r'''#!/bin/bash
prompt=
printf '%s\n' "$@" >> "$T/agy-flags"
for a in "$@"; do
  case "$a" in -p=*) prompt=${a#-p=} ;; esac
done
result=$(echo "$prompt" | grep -oE '/[^ ]*/results/[A-Za-z0-9-]+\.txt' | head -1)
kind=build skill=solid-code; case $result in *-hunt.txt) kind=hunt skill=bug-hunt ;; esac
n=$(basename "$result" .txt); n=${n%-hunt}
echo "agy-$kind $n" >> "$T/calls"; echo "$prompt" > "$T/agy-prompt-$kind-$n"
does=$(echo " $FAKE " | grep -oE " $n:$kind:[a-z]+" | cut -d: -f3)
echo '{"event":"init","conversation_id":"c1","init":{"model":"gemini-helium-high","permission_mode":"always-proceed"}}'
echo '{"event":"step_update","step_update":{"step_index":1,"state":"DONE","step_type":"agent_response","usage":{"input_tokens":100000,"cache_read_tokens":50000}}}'
if [ "$does" = deniedskill ]; then
  echo '{"event":"step_update","step_update":{"step_index":2,"state":"ERROR","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":".claude/skills/'$skill'/SKILL.md"},"error":{"message":"denied"}}}}'
elif [ "$does" != unskilled ]; then
  echo '{"event":"step_update","step_update":{"step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":".claude/skills/'$skill'/SKILL.md"},"output":"10 lines"}}}'
fi
echo '{"event":"step_update","step_update":{"step_index":3,"state":"DONE","step_type":"agent_response","usage":{"input_tokens":20000,"cache_read_tokens":30000}}}'
if [ "$does" = statuserr ]; then
  echo '{"event":"result","result":{"conversation_id":"c1","status":"ERROR","error":"Individual quota reached","duration_seconds":10,"num_turns":1,"usage":{"input_tokens":100,"cache_read_tokens":0}}}'
  exit 0
fi
[ "$does" = todo ] && [ ! -e "$T/did-todo" ] && { touch "$T/did-todo"; echo '// TODO later' >> src/page.js; }
[ $kind = hunt ] && sed -i.bak '/TODO/d' src/page.js && rm -f src/page.js.bak
echo "// $kind $n" >> src/page.js; git add -A; git commit -qm "$kind $n"
{ echo DONE
  [ $kind = hunt ] && echo "Risk: low" && printf '%s: tried\n' Stranger Twice Halfway Edges Clock Untrue Before; } > "$result"
echo '{"event":"result","result":{"conversation_id":"c1","status":"SUCCESS","response":"DONE\n","duration_seconds":60,"num_turns":1,"usage":{"input_tokens":120000,"cache_read_tokens":80000}}}'
'''


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()).resolve()
        self.main = self.t / 'shop'
        (self.t / 'bin').mkdir()
        for name, text in (('claude', CLAUDE), ('gh', GH)):
            (self.t / 'bin' / name).write_text(text)
            (self.t / 'bin' / name).chmod(0o755)
        self.env = {**os.environ, 'T': str(self.t), 'PATH': f'{self.t}/bin:{os.environ["PATH"]}', 'RAG_HOME': f'{self.t}/rag', 'GITHUB_WAIT': '0', 'GITHUB_TRIES': '2',
                    'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t.test', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t.test'}
        self.sh('git init -q --bare origin.git && git init -q -b main shop && cd shop && git remote add origin ../origin.git && mkdir src && echo "// page" > src/page.js', self.t)
        self.run_pipeline('setup')
        self.sh('git add -A && git commit -qm first')
        self.settings()

    def settings(self, checks="('true')", lint='', risky='payment'):
        (self.main / '.pipeline/config.sh').write_text(f"BASE=main\nCHECKS={checks}\nLINT_COUNT='{lint}'\nCODE_PATHS=(src)\nRISKY='{risky}'\n")

    def sh(self, command, folder=None):
        return subprocess.run(['bash', '-c', command], cwd=folder or self.main, env=self.env, check=True, capture_output=True, text=True).stdout

    def run_pipeline(self, *args, **env):
        done = subprocess.run([KIT / 'pipeline.sh', *args], cwd=self.main, env={**self.env, **env}, capture_output=True, text=True, timeout=60)
        self.out = done.stdout + done.stderr
        return done.returncode

    def queue(self, *items):
        (self.main / '.pipeline/queue.txt').write_text('# the list\n' + '\n'.join(items) + '\n')

    def lines(self, name):
        file = self.t / name
        return file.read_text().split('\n')[:-1] if file.exists() else []

    def done(self):
        return (self.main / '.pipeline/done.txt').read_text().split()

    def test_safe_tickets_are_tested_together_and_a_risky_one_at_once(self):
        self.queue('1', '2', '# 9', '3', '4', '5', '6')
        self.assertEqual(self.run_pipeline('run', '5', FAKE='4:build:risky'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'hunt 2', 'build 3', 'hunt 3', 'build 4', 'hunt 4', 'test run', 'build 5', 'hunt 5', 'test run', 'test run'])
        self.assertEqual(self.done(), ['1', '2', '3', '4', '5'])
        self.assertEqual(self.run_pipeline('run'), 0, self.out)  # The last one is not left untested
        self.assertEqual(self.lines('calls')[-3:], ['build 6', 'hunt 6', 'test run'])
        self.assertEqual(self.lines('left-over'), [])
        self.assertIn('Start with', '\n'.join(self.lines('prompt-build-2')))
        self.assertEqual(self.sh('git status --porcelain; git branch --show-current').strip(), 'main')  # The own folder stays as it was
        self.assertEqual(self.sh('git ls-remote --heads origin | grep -vc test-run/ || true').strip(), '0')

    def test_the_next_ticket_starts_while_github_tests_and_repairs_a_failure(self):
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky 2:build:risky', GH_FAILS='1'), 0, self.out)
        # The answer for 1 comes after 2 is built. It is red, so 2 repairs it and is tested before 3 starts
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'hunt 2', 'test run', 'hunt 2', 'test run', 'build 3', 'hunt 3', 'test run'])
        self.assertIn('before #2', '\n'.join(self.lines('prompt-hunt-2')))
        self.assertEqual(self.done(), ['1', '2', '3'])

    def test_one_hunt_covers_a_group_of_tickets(self):
        self.queue('1-01', '1-02', '2', '3-01', '3-02', 'TESTS-1', '4')
        fake = '1-01:build:risky 1-02:build:risky'
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='4', FAKE=fake), 0, self.out)
        # 3 has two parts and does not fit any more, so it is not cut. A TESTS line ends a group too
        self.assertEqual([c for c in self.lines('calls') if c != 'test run'],
                         ['build 1-01', 'build 1-02', 'build 2', 'hunt 2', 'build 3-01', 'build 3-02', 'hunt 3-02', 'build TESTS-1', 'build 4', 'hunt 4'])
        self.assertEqual(self.done(), ['1-01', '1-02', '2', '3-01', '3-02', 'TESTS-1', '4'])
        told = '\n'.join(self.lines('prompt-hunt-2'))
        self.assertIn('not hunted yet: 1-01 1-02 2.', told)
        self.assertIn(self.sh('git rev-parse main').strip() + '..HEAD', told)  # From the start of the first one
        self.assertNotIn('covers several tickets', '\n'.join(self.lines('prompt-hunt-4')))

    def test_a_group_is_tested_at_once_when_its_first_ticket_was_risky(self):
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='2', FAKE='1:build:risky'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'build 2', 'hunt 2', 'build 3', 'hunt 3', 'test run', 'test run'])

    def test_a_group_survives_a_crash_a_stop_and_a_shorter_list(self):
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='3', FAKE='2:build:crash'), 1)
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='3', FAKE='3:hunt:crash'), 1)
        self.assertEqual(self.done(), ['1', '2'])
        self.assertEqual(self.run_pipeline('status'), 0)
        self.assertIn('no hunt yet 1', self.out)
        self.queue('1', '2')  # 3 was taken off, but the hunt still comes
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='3'), 0, self.out)
        self.assertEqual(self.lines('calls')[-2:], ['hunt 3', 'test run'])
        self.assertIn('not hunted yet: 1 2 3.', '\n'.join(self.lines('prompt-hunt-3')))
        self.assertEqual((self.main / '.pipeline/unhunted.txt').read_text(), '')

    def test_a_refused_code_check_does_not_wait_for_the_group(self):
        self.queue('1', '2', '3')
        self.run_pipeline('run', HUNT_GROUP='3', FAKE='1:build:todo')
        self.assertEqual(self.lines('calls')[:2], ['build 1', 'hunt 1'])
        self.assertIn('Left-over', '\n'.join(self.lines('prompt-hunt-1')))

    def test_the_last_ticket_without_code_does_not_leave_the_group_unhunted(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='3', FAKE='2:build:nocode'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'build 2', 'hunt 2', 'test run'])

    def limited_claude(self, used, code):
        """Claude reports that $used of its limit is gone, new in an hour. With code 1 it is cut off in the middle"""
        (self.t / 'bin/agy').write_text(AGY)
        (self.t / 'bin/agy').chmod(0o755)
        claude = self.t / 'bin/claude'
        event = json.dumps({'type': 'rate_limit_event', 'rate_limit_info': {'status': 'rejected' if code else 'allowed_warning', 'unifiedWindows': {
            'five_hour': {'utilization': used, 'resetsAt': int(time.time()) + 3600, 'status': 'rejected' if code else 'allowed'}, 'seven_day': {'utilization': 0.2, 'resetsAt': int(time.time()) + 90000, 'status': 'allowed'}}}})
        cut = "echo half > src/half.js; echo cut >> \"$T/calls\"; exit 1\n" if code else ''
        claude.write_text(CLAUDE.replace('\n', f"\necho '{event}'\n{cut}", 1))

    def test_antigravity_continues_when_the_claude_limit_ends_a_session(self):
        self.limited_claude(1, 1)
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', ENGINE='auto'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['cut', 'agy-build 1', 'agy-hunt 1', 'agy-build 2', 'agy-hunt 2', 'test run'])
        self.assertIn('did not finish', '\n'.join(self.lines('agy-prompt-build-1')))
        (self.main / '.pipeline/claude-limit').write_text('1')  # The limit is new again
        (self.t / 'bin/claude').write_text(CLAUDE)
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', ENGINE='auto'), 0, self.out)
        self.assertEqual(self.lines('calls')[-3:], ['build 3', 'hunt 3', 'test run'])

    def test_antigravity_takes_the_next_session_when_the_claude_limit_is_nearly_used(self):
        self.limited_claude(0.55, 0)
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', ENGINE='auto', CLAUDE_UNTIL='50', NOTIFY='echo "$1" >> "$T/told"'), 0, self.out)
        self.assertEqual(len(self.lines('told')), 1)
        self.assertIn('Antigravity goes on until', self.lines('told')[0])
        self.assertEqual(self.lines('calls'), ['build 1', 'agy-hunt 1', 'test run'])

    def test_claude_builds_its_own_tickets_and_hunts_and_antigravity_builds_the_others(self):
        self.limited_claude(0.1, 0)
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', ENGINE='auto', CLAUDE_ONLY='2|9-.*', HUNT_GROUP='3'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['agy-build 1', 'build 2', 'agy-build 3', 'hunt 3', 'test run'])

    def test_at_the_limit_the_simple_tickets_go_first_and_the_work_for_claude_waits(self):
        self.limited_claude(0.1, 0)
        self.queue('1', '2-01', '2-02', '3', '4', 'TESTS-1', '5')
        (self.main / '.pipeline/claude-limit').write_text(str(int(time.time()) + 12))
        self.assertEqual(self.run_pipeline('run', '6', ENGINE='auto', CLAUDE_ONLY='1|2-01', HUNT_GROUP='2', WAIT_STEP='1'), 0, self.out)
        calls = [c for c in self.lines('calls') if c != 'test run']
        # 2-02 needs its first part, so it waits too. Nothing but Claude touches 1, 2-01, the hunts and the tests
        self.assertEqual(calls[:2], ['agy-build 3', 'agy-build 4'])
        self.assertEqual([c for c in calls if 'build' in c], ['agy-build 3', 'agy-build 4', 'build 1', 'build 2-01', 'agy-build 2-02', 'build TESTS-1'])
        self.assertFalse([c for c in calls if c.startswith('agy-hunt')])
        self.assertIn('waits for the new Claude limit', self.out)
        self.assertEqual((self.main / '.pipeline/unhunted.txt').read_text(), '')

    def test_a_repair_by_antigravity_does_not_replace_the_hunt_by_claude(self):
        self.limited_claude(0.1, 0)
        self.queue('1', '2')
        (self.main / '.pipeline/claude-limit').write_text(str(int(time.time()) + 15))
        self.assertEqual(self.run_pipeline('run', ENGINE='auto', CLAUDE_ONLY='9', HUNT_GROUP='5', WAIT_STEP='1', FAKE='1:build:todo'), 0, self.out)
        self.assertEqual([c for c in self.lines('calls') if c != 'test run'], ['agy-build 1', 'agy-hunt 1', 'agy-build 2', 'hunt 2'])
        self.assertIn('not hunted yet: 1 2.', '\n'.join(self.lines('prompt-hunt-2')))

    def test_a_begun_ticket_goes_on_first_and_a_limit_of_days_does_not_stop_the_work(self):
        self.limited_claude(0.1, 0)
        self.queue('1', '2')
        (self.main / '.pipeline/claude-limit').write_text(str(int(time.time()) + 3600))
        self.assertEqual(self.run_pipeline('run', '1', ENGINE='auto', CLAUDE_ONLY='1', FAKE='2:build:statuserr'), 1)
        (self.main / '.pipeline/claude-limit').write_text('1')
        self.assertEqual(self.run_pipeline('run', '1', ENGINE='auto', CLAUDE_ONLY='1'), 0, self.out)
        self.assertEqual(self.done(), ['2'])
        (self.main / '.pipeline/claude-limit').write_text(str(int(time.time()) + 200000))
        self.assertEqual(self.run_pipeline('run', ENGINE='auto', CLAUDE_ONLY='1'), 0, self.out)
        self.assertEqual(self.lines('calls')[-3:-1], ['agy-build 1', 'agy-hunt 1'])

    def test_claude_alone_waits_at_its_limit_and_other_errors_do_not_switch(self):
        self.limited_claude(1, 1)
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', ENGINE='claude'), 1)
        self.assertEqual(self.lines('calls'), ['cut'])
        self.setUp()
        self.limited_claude(0.2, 0)
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', ENGINE='auto', FAKE='1:build:crash'), 1)
        self.assertEqual(self.lines('calls'), ['build 1'])

    def test_a_hunt_that_was_cut_off_goes_on_and_does_not_wait_for_the_group(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', FAKE='1:hunt:crash'), 1)
        (self.t / 'shop-build/src/half.js').write_text('// half a repair\n')  # The next hunt saves it
        self.assertEqual(self.run_pipeline('run', HUNT_GROUP='5'), 0, self.out)
        self.assertEqual(self.lines('calls')[:4], ['build 1', 'hunt 1', 'hunt 1', 'build 2'])

    def test_the_antigravity_lock_has_no_simple_way_around(self):
        import sys
        sys.path.insert(0, str(KIT))
        from agy_guard import check_forbidden
        for command in ('if true; then git push; fi', 'for i in 1; do git push; done', '{ git push; }', '! git push', 'eval "git push"', 'echo a | xargs git push',
                        'gh api -X POST repos/a/b/issues', 'gh issue delete 3', 'gh repo delete x', 'gh workflow run tests'):
            self.assertTrue(check_forbidden(command), command)
        for command in ('git status', 'git merge-base a b', 'gh issue view 3', 'gh run list', 'gh api repos/a/b', 'if git diff; then echo push; fi'):
            self.assertIsNone(check_forbidden(command), command)

    def test_an_old_branch_named_test_does_not_stop_a_test_group(self):
        self.sh('git branch test')
        self.queue('1', 'TESTS-1')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertIn('TESTS-1', self.done())

    def test_a_failure_of_the_last_tests_is_told_and_repaired_later(self):
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', '2', FAKE='1:build:risky 2:build:nocode', GH_FAILS='1'), 1)
        self.assertIn('its tests failed', self.out)
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'test run', 'build 3', 'hunt 3', 'test run'])
        self.assertIn('button is gone', '\n'.join(self.lines('prompt-hunt-3')))

    def test_an_end_of_run_test_failure_with_no_more_tickets_is_repaired_on_next_run(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky 2:build:nocode', GH_FAILS='1'), 1)
        self.assertIn('its tests failed', self.out)
        self.assertEqual(self.run_pipeline('status'), 0, self.out)
        self.assertIn('failed', self.out.lower())
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'test run', 'hunt 1', 'test run'])
        self.assertIn('button is gone', '\n'.join(self.lines('prompt-hunt-1')))
        self.assertEqual(self.done(), ['1', '2'])

    def test_a_failed_download_on_github_runs_once_more_and_is_not_repaired(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1', GH_NETWORK='1'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'test run', 'test run'])
        self.assertEqual(self.lines('reruns'), ['run rerun 7 --failed'])

    def test_a_download_that_fails_twice_is_told(self):
        self.queue('1')
        self.run_pipeline('run', GH_FAILS='9', GH_NETWORK='1')
        self.assertEqual(self.lines('reruns'), ['run rerun 7 --failed'])
        self.assertIn('failed to do request', self.out)

    def test_a_session_starts_small_and_with_the_guard(self):
        claude = self.t / 'bin/claude'
        claude.write_text(claude.read_text().replace('\n', '\nprintf "%s\\n" "$@" >> "$T/flags"\n', 1))
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', '1'), 0, self.out)
        flags = self.lines('flags')
        self.assertIn('--strict-mcp-config', flags)
        hook = json.loads(flags[flags.index('--settings') + 1])['hooks']['PreToolUse'][0]['hooks'][0]['command']
        long = self.t / 'long.ts'
        long.write_text('export function award() {\n' + '  x();\n' * 300 + '}\n')
        (self.t / 'short.ts').write_text('x();\n' * 20)
        def ask(command, tool='Bash'):
            data = {'file_path': command} if tool == 'Read' else {'command': command}
            done = subprocess.run(['bash', '-c', hook], input=json.dumps({'tool_name': tool, 'tool_input': data, 'cwd': str(self.t)}), capture_output=True, text=True)
            return done.returncode, done.stderr
        for command in ('cat long.ts', 'cd / && cat ' + str(long), 'cat short.ts long.ts', "sed -n '1,300p' long.ts"):
            code, told = ask(command)
            self.assertEqual(code, 2, command)
            self.assertIn('1: export function award()', told)
        self.assertEqual(ask(str(long), 'Read')[0], 2)
        for command in ('cat short.ts', "sed -n '1,40p' long.ts", 'cat long.ts | head -5', 'cat long.ts > copy.ts', 'cat gone.ts', "cat 'broken"):
            self.assertEqual(ask(command), (0, ''), command)
        self.assertEqual(subprocess.run(['bash', '-c', hook], input='no json', capture_output=True, text=True).returncode, 0)
        (self.main / '.pipeline/config.sh').write_text((self.main / '.pipeline/config.sh').read_text() + 'SESSION_FLAGS=()\n')
        (self.t / 'flags').unlink()
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertNotIn('--strict-mcp-config', self.lines('flags'))

    def test_a_search_that_works_badly_is_in_the_journal(self):
        settings = self.main / '.pipeline/rag.json'
        data = json.loads(settings.read_text())
        data['vectors'] = {'server': '/nowhere/server', 'model': '/nowhere/model'}
        settings.write_text(json.dumps(data))
        self.queue('1')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertIn('**search problem**: rag: vectors: /nowhere/server does not exist', (self.main / '.pipeline/JOURNAL.md').read_text())

    def test_waiting_tickets_are_tested_when_the_last_one_has_no_code(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', FAKE='2:build:nocode'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'test run'])

    def test_a_failed_test_goes_back_to_claude_once(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'test run', 'hunt 1', 'test run'])
        self.assertIn('button is gone', '\n'.join(self.lines('prompt-hunt-1')))

    def test_stops_when_tests_fail_twice_or_github_does_not_answer(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', GH_FAILS='2'), 1)
        self.assertEqual(self.done(), [])
        self.assertEqual(self.run_pipeline('run', GH_OFF='1'), 1)
        self.assertIn('did not start the tests', self.out)
        self.assertEqual(self.done(), [])

    def test_does_not_believe_claude(self):
        for does, reason in (('unskilled', 'was not loaded'), ('dirty', 'not everything was committed'), ('silent', 'no result'), ('blocked', 'is blocked'), ('crash', 'ended with an error')):
            with self.subTest(does):
                self.setUp()
                self.queue('1')
                self.assertEqual(self.run_pipeline('run', FAKE=f'1:build:{does}'), 1)
                self.assertIn(reason, self.out)
                self.assertEqual(self.done(), [])

    def test_refuses_leftovers_failing_checks_and_new_lint_warnings(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:todo'), 1)
        self.assertIn('Left-over', self.out)
        self.setUp()
        self.queue('1')
        self.settings(checks="('true' 'grep -q nothing src/page.js')")
        self.assertEqual(self.run_pipeline('run'), 1)
        self.assertIn('this check fails: grep -q nothing', self.out)
        self.setUp()
        self.queue('1')
        self.settings(lint='grep -c "//" src/page.js')
        self.assertEqual(self.run_pipeline('run'), 1)
        self.assertIn('warnings, before it had 1', self.out)

    def test_goes_on_where_it_stopped(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', FAKE='1:hunt:crash'), 1)
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertEqual(self.lines('calls')[:4], ['build 1', 'hunt 1', 'hunt 1', 'build 2'])

    def test_risky_pattern_accepts_manual_alternation_syntax(self):
        self.settings(risky=r'payment\|auth')
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['build 1', 'hunt 1', 'build 2', 'hunt 2', 'test run', 'test run'])

    def test_a_stop_before_the_first_session_does_not_blind_the_code_check(self):
        self.queue('1', '2')
        self.settings(lint='echo 1')
        self.sh('git worktree add -q -b feat/ticket-1 ../shop-build main')  # Killed while the lint warnings were counted
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky 1:hunt:todo'), 1)
        self.assertIn('Left-over', self.out)
        self.assertNotIn('The lint check did not run', self.out)
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky'), 1)  # The invented TODO is still there
        start = (self.main / '.pipeline/start-of-1').read_text().strip()
        self.assertEqual(start, self.sh('git rev-parse main').strip())
        gate = subprocess.run([KIT / 'gate.sh', self.t / 'shop-build', '', self.t / 'log', '', '', 'src'], env={**self.env, 'TEST_FILES': 'test'}, capture_output=True, text=True)
        self.assertEqual((gate.returncode, 'unknown' in gate.stdout), (1, True))

    def test_a_ticket_that_is_built_again_is_really_built(self):
        self.queue('1', '2')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.sh('git -C ../shop-build switch -q --detach feat/ticket-1 && git branch -q -D feat/ticket-2 && git push -q origin --delete test-run/2 && echo 1 > .pipeline/done.txt')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertEqual(self.lines('calls').count('build 2'), 2)

    def test_a_failure_reaches_the_next_hunt_also_after_a_crash(self):
        self.queue('1', '2', '3')
        self.assertEqual(self.run_pipeline('run', '2', FAKE='1:build:risky 2:build:nocode', GH_FAILS='1'), 1)
        self.assertEqual(self.run_pipeline('run', FAKE='3:hunt:crash', GH_FAILS='1'), 1)
        (self.t / 'prompt-hunt-3').unlink()
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1'), 0, self.out)
        self.assertIn('button is gone', '\n'.join(self.lines('prompt-hunt-3')))

    def test_a_kill_while_a_failure_is_written_down_does_not_lose_it(self):
        self.queue('1', '2')
        for tool in ('touch', 'mv'):  # kill -9 at the moment the failure is saved
            (self.t / 'bin' / tool).write_text(f'#!/bin/bash\ncase "$*" in *must-test) [ -e "$T/killed" ] || {{ /usr/bin/touch "$T/killed"; kill -9 $PPID; exit 1; }} ;; esac\nexec $(PATH=/bin:/usr/bin command -v {tool}) "$@"\n')
            (self.t / 'bin' / tool).chmod(0o755)
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky 2:build:nocode', GH_FAILS='2'), -9)
        self.run_pipeline('run', GH_FAILS='2')
        self.run_pipeline('run', GH_FAILS='2')
        self.assertIn('button is gone', '\n'.join(self.lines('prompt-hunt-1')))

    def test_a_run_does_not_end_well_while_a_failure_is_open(self):
        self.queue('1', '2', '3', '4')
        self.assertEqual(self.run_pipeline('run', '2', FAKE='1:build:risky 2:build:nocode', GH_FAILS='1'), 1)
        self.assertEqual(self.run_pipeline('run', '1', FAKE='3:build:nocode', GH_FAILS='1'), 1)
        self.assertIn('not repaired yet', self.out)
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1'), 0, self.out)

    def test_a_cancelled_test_run_is_started_again_by_the_next_run(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', FAKE='1:build:risky', GH_CANCELLED='1', GITHUB_TRIES='1'), 1)
        self.assertIn('completed cancelled', self.out)
        self.assertEqual(self.done(), [])
        self.assertEqual(self.run_pipeline('run', GH_CANCELLED='1'), 0, self.out)
        self.assertEqual(self.done(), ['1'])

    def test_the_cause_is_told_when_no_test_failed(self):
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', GH_FAILS='1', GH_GREEN_REPORT='1'), 0, self.out)
        self.assertIn('TypeError: boom', '\n'.join(self.lines('prompt-hunt-1')))

    def test_the_report_reader_survives_files_it_does_not_know(self):
        reports = self.t / 'reports'
        reports.mkdir()
        (reports / 'a.json').write_text('{"testResults": [{"name": "x", "status": "failed", "message": null, "assertionResults": []}, {"other": 1}]}')
        (reports / 'b.xml').write_text('<testsuite><testcase name="opens"><failure message="button is gone"/></testcase></testsuite>')
        done = subprocess.run(['python3', KIT / 'report.py', reports, self.t / 'log'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('x | the file did not run', done.stdout)
        self.assertIn('button is gone', done.stdout)

    def adds(self, commands):
        """Claude also does this in each session."""
        claude = self.t / 'bin/claude'
        claude.write_text(claude.read_text().replace('git add -A;', commands + '; git add -A;'))

    def test_finds_tests_that_were_switched_off_or_moved_away_anywhere(self):
        for commands, reason in (('mkdir -p tests; echo "it.skip(1)" >> tests/a.test.js', 'Tests switched off'),
                                 ('echo "sk-pro""j-aaaaaaaaaaaaaaaaaaaaaaaa" >> src/key.js', 'looks like a real key'),
                                 ('echo "github_pa""t_aaaaaaaaaaaaaaaaaaaaaaaa" >> src/key.js', 'looks like a real key'),
                                 ('[ ! -e tests/zähler.js ] || git rm -q tests/zähler.js', 'Test files were deleted'),
                                 ('[ ! -e tests/zähler.js ] || git mv tests/zähler.js src/old.js', 'Test files were deleted')):
            with self.subTest(commands):
                self.setUp()
                self.sh('mkdir tests && seq 50 > tests/zähler.js && git add -A && git commit -qm tests')  # Outside of CODE_PATHS
                self.queue('1')
                self.adds(commands)
                self.assertEqual(self.run_pipeline('run'), 1)
                self.assertIn(reason, self.out)

    def test_a_risky_file_is_seen_whatever_its_name_and_also_when_renamed(self):
        for commands in ('mkdir -p src/pay; echo "// $n" >> src/pay/zähler.js', '[ ! -e src/pay/a.js ] || git mv src/pay/a.js src/other.js'):
            with self.subTest(commands):
                self.setUp()
                self.sh('mkdir src/pay && seq 50 > src/pay/a.js && git add -A && git commit -qm pay')
                self.settings(risky='^src/pay/')
                self.queue('1', '2')
                self.adds(commands)
                self.assertEqual(self.run_pipeline('run'), 0, self.out)
                self.assertEqual(self.lines('calls').count('test run'), 2)

    def test_settings_from_the_environment_count(self):
        self.queue('1')
        notes = self.t / 'notes'
        notes.mkdir()
        self.assertEqual(self.run_pipeline('run', BRANCHES='own/t-', NOTES=str(notes), PACK_TOKENS='1', RAG_SETTINGS='/nowhere.json'), 0, self.out)
        self.assertIn('own/t-1', self.sh('git branch'))
        self.assertTrue((notes / 'TICKETS.md').exists())
        self.assertIn('No settings at /nowhere.json', (self.main / '.pipeline/JOURNAL.md').read_text())

    def test_a_project_folder_with_special_letters(self):
        self.main = self.main.rename(self.t / 'R&D|shop')
        self.queue('1')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertIn(f'Work only in {self.main}-build,', '\n'.join(self.lines('prompt-build-1')))

    def test_a_session_without_a_pack_is_in_the_journal(self):
        crash = self.t / 'rag.py'
        crash.write_text('#!/bin/sh\necho Traceback >&2\nexit 1\n')
        crash.chmod(0o755)
        for rag, told in ((str(crash), True), ('/nowhere/rag.py', True), ('off', False)):
            with self.subTest(rag):
                self.setUp()
                self.queue('1')
                self.assertEqual(self.run_pipeline('run', RAG=rag), 0, self.out)
                self.assertEqual('**search problem**: no context pack' in (self.main / '.pipeline/JOURNAL.md').read_text(), told)

    def test_no_second_claude_works_beside_one_that_outlived_its_run(self):
        self.queue('1')
        claude = self.t / 'bin/claude'
        claude.write_text(claude.read_text().replace('prompt=$(cat);', '[ -e "$T/begun" ] || { touch "$T/begun"; sleep 5; touch "$T/ended"; exit 1; }; prompt=$(cat);'))
        first = subprocess.Popen([KIT / 'pipeline.sh', 'run'], cwd=self.main, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while not (self.t / 'begun').exists():
            time.sleep(0.05)
        first.kill()
        first.wait()
        self.assertEqual(self.run_pipeline('run'), 1)
        self.assertIn('its Claude is still working', self.out)
        while not (self.t / 'ended').exists():
            time.sleep(0.05)
        time.sleep(0.5)
        self.assertEqual(self.run_pipeline('run'), 0, self.out)

    def test_a_new_build_folder_goes_on_with_the_finished_tickets(self):
        self.queue('1', '2')
        with open(self.main / '.pipeline/config.sh', 'a') as config:
            config.write("INSTALL='echo installed >> $T/calls'\n")
        self.env['T'] = str(self.t)
        self.assertEqual(self.run_pipeline('run', '1'), 0, self.out)
        self.sh('git worktree remove --force ../shop-build')
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertIn('build 1', self.sh('cat ../shop-build/src/page.js'))
        self.assertEqual(self.lines('calls').count('installed'), 2)

    def test_two_pushes_at_once_keep_their_own_reasons(self):
        for name, first, last in (('red', 'self.fail("the red one")', 'time.sleep(3)'), ('green', 'pass', 'pass')):
            (self.t / name / 'tests').mkdir(parents=True)
            for part, body in (('test_rag', first), ('test_bench', 'pass'), ('test_pipeline', last)):
                (self.t / name / f'tests/{part}.py').write_text(f'import time, unittest\nclass T(unittest.TestCase):\n    def test(self):\n        {body}\n')
            self.sh('git init -q', self.t / name)
        env = {**self.env, 'TMPDIR': str(self.t)}
        red = subprocess.Popen([KIT.parent / 'hooks/pre-push'], cwd=self.t / 'red', env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        time.sleep(1.5)
        green = subprocess.run([KIT.parent / 'hooks/pre-push'], cwd=self.t / 'green', env=env, capture_output=True, text=True)
        told = red.communicate()[0]
        self.assertEqual((green.returncode, red.returncode), (0, 1), green.stdout)
        self.assertIn('the red one', told)

    def test_split_tickets_and_task_cmd(self):
        self.queue('1-01', '1-02')
        (self.t / 'bin/gh').write_text('#!/bin/bash\n[ "$1 $2" = "issue view" ] && exit 1\n' + (self.t / 'bin/gh').read_text().split('\n', 1)[1])
        (self.t / 'bin/gh').chmod(0o755)
        task_script = self.t / 'read-task.sh'
        task_script.write_text('#!/bin/bash\necho "Custom task for $1 page"\n')
        task_script.chmod(0o755)
        with open(self.main / '.pipeline/config.sh', 'a') as config:
            config.write(f"TASK_CMD='{task_script} \"$1\"'\n")
        self.assertEqual(self.run_pipeline('run'), 0, self.out)
        self.assertEqual(self.done(), ['1-01', '1-02'])
        self.assertIn('feat/ticket-1-02', self.sh('git branch'))
        self.assertNotIn('**search problem**', (self.main / '.pipeline/JOURNAL.md').read_text())

    def test_agy_engine_runs_with_real_stream_json_and_guard(self):
        (self.t / 'bin/agy').write_text(AGY)
        (self.t / 'bin/agy').chmod(0o755)
        self.queue('1')
        self.assertEqual(self.run_pipeline('run', ENGINE='agy', MODEL='gemini-helium-high'), 0, self.out)
        self.assertEqual(self.lines('calls'), ['agy-build 1', 'agy-hunt 1', 'test run'])
        flags = self.lines('agy-flags')
        self.assertIn('--output-format', flags)
        self.assertIn('stream-json', flags)
        self.assertIn('--model', flags)
        self.assertIn('gemini-helium-high', flags)
        guard_dir = self.main / '.pipeline/agy-guard'
        self.assertIn(str(guard_dir), flags)
        hooks_cfg = json.loads((guard_dir / '.agents/hooks.json').read_text())
        self.assertIn('pipeline-guard', hooks_cfg)
        self.assertIn('Co-Authored-By: gemini-helium-high', '\n'.join(self.lines('agy-prompt-build-1')))
        journal = (self.main / '.pipeline/JOURNAL.md').read_text()
        self.assertIn('Antigravity (gemini-helium-high)', journal)
        self.assertIn('1 min, 2 turns, 0.2M tokens read', journal)

        # Unskilled, denied skill read, and status=ERROR are all rejected
        for does, reason in (('unskilled', 'was not loaded'), ('deniedskill', 'was not loaded'), ('statuserr', 'ended with an error')):
            with self.subTest(does):
                self.setUp()
                (self.t / 'bin/agy').write_text(AGY)
                (self.t / 'bin/agy').chmod(0o755)
                self.queue('1')
                self.assertEqual(self.run_pipeline('run', ENGINE='agy', MODEL='gemini-helium-high', FAKE=f'1:build:{does}'), 1)
                self.assertIn(reason, self.out)
                self.assertEqual(self.done(), [])

        # Unknown ENGINE fails cleanly
        self.assertEqual(self.run_pipeline('run', ENGINE='bogus'), 2)
        self.assertIn("Unknown ENGINE 'bogus'", self.out)

    def test_agy_guard_denies_forbidden_git_gh_and_long_files(self):
        guard = KIT / 'agy_guard.py'
        long_file = self.t / 'long.ts'
        long_file.write_text('export function award() {\n' + '  x();\n' * 300 + '}\n')

        def ask(tool, args):
            done = subprocess.run(
                ['python3', guard],
                input=json.dumps({'toolCall': {'name': tool, 'args': args}, 'cwd': str(self.t)}),
                capture_output=True, text=True, check=True,
            )
            return json.loads(done.stdout)

        for cmd in (
            'git push',
            'git push origin main',
            'git -C /tmp/repo push origin test',
            '/usr/bin/git push origin main',
            'cd src && git push origin main',
            'bash -c "echo ok && git push"',
            'echo $(git push origin main)',
            'git merge main',
            'gh pr create --title x',
            'gh pr list',
            'gh -R a/b pr merge 1',
            'gh issue create --title x',
            'gh issue edit 1',
            'gh issue close 1',
            'gh issue comment 1 --body hi',
        ):
            res = ask('run_command', {'CommandLine': cmd})
            self.assertEqual(res['decision'], 'deny', cmd)

        for cmd in (
            'git status',
            'git merge-base main HEAD',
            'git commit -m "document git push lock"',
            'git commit -m "note (git push) in parens"',
            'gh issue view 12',
            'gh run list',
            'echo "git push"',
        ):
            res = ask('run_command', {'CommandLine': cmd})
            self.assertEqual(res['decision'], 'allow', cmd)

        denied_read = ask('read_file', {'Path': str(long_file)})
        self.assertEqual(denied_read['decision'], 'deny')
        self.assertIn('1: export function award()', denied_read['reason'])
        self.assertEqual(ask('read_file', {'Path': str(long_file), 'StartLine': 1, 'EndLine': 50})['decision'], 'allow')
        self.assertEqual(ask('run_command', {'CommandLine': f'cat {long_file}'})['decision'], 'deny')
        self.assertEqual(ask('run_command', {'CommandLine': f"sed -n '1,40p' {long_file}"})['decision'], 'allow')


if __name__ == '__main__':
    unittest.main()
