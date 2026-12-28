#!/usr/bin/env python3
"""Antigravity PreToolUse hook for pipeline sessions.

1. Hard locks: denies git push, git merge (allowing git merge-base), gh pr,
   and gh issue create/edit/close/comment, even when toolPermission is always-proceed.
2. Context guard: applies read_guard.py limits to read_file/view_file and run_command.
"""
import json, os, re, shlex, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import read_guard
except Exception:
    read_guard = None

FORBIDDEN_ISSUE_ACTIONS = frozenset({'create', 'edit', 'close', 'comment'})
WRAPPER_CMDS = frozenset({'env', 'sudo', 'command', 'exec', 'nohup', 'time', 'xargs', 'nice', 'caffeinate'})
KEYWORDS = frozenset({'if', 'then', 'elif', 'else', 'while', 'until', 'do', '{', '!'})
GH_READS = frozenset({'view', 'list', 'status', 'diff', 'watch', 'download'})
SHELL_CMDS = frozenset({'sh', 'bash', 'zsh', 'dash', 'ksh'})
GIT_VALUE_OPTS = frozenset({'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env'})
GH_VALUE_OPTS = frozenset({'-R', '--repo', '--hostname', '-h'})
FALLBACK_DENY = re.compile(
    r'(?:^|[;&|()]\s*|\bsudo\s+)(?:/\S+/)?(?:'
    r'git\s+(?:-[A-Za-z]\s+\S+\s+|--\S+\s+)*(?:push|merge)(?:\s|$)|'
    r'gh\s+(?:-[A-Za-z]\s+\S+\s+|--\S+\s+)*(?:pr(?:\s|$)|issue\s+(?:create|edit|close|comment)(?:\s|$))'
    r')'
)


def _substitutions(command):
    """Yield inner strings of $(...) and `...` command substitutions."""
    depth = 0
    start = None
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == '\\' and i + 1 < len(command):
            i += 2
            continue
        if ch == '$' and i + 1 < len(command) and command[i + 1] == '(':
            if depth == 0:
                start = i + 2
            depth += 1
            i += 2
            continue
        if ch == ')' and depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                yield command[start:i]
                start = None
        i += 1
    for match in re.finditer(r'`([^`]+)`', command):
        yield match.group(1)


def _skip_wrappers(words):
    i = 0
    while i < len(words):
        w = words[i]
        if w in KEYWORDS:
            i += 1
            continue
        if '=' in w and not w.startswith('-') and re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', w):
            i += 1
            continue
        base = os.path.basename(w)
        if base in WRAPPER_CMDS:
            i += 1
            while i < len(words) and words[i].startswith('-') and words[i] != '--':
                i += 1
            continue
        break
    return words[i:]


def _skip_opts(words, value_opts):
    i = 1
    while i < len(words) and words[i].startswith('-'):
        opt = words[i]
        if opt == '--':
            return words[i + 1:]
        if opt in value_opts:
            i += 2
            continue
        if opt.startswith('-C') and len(opt) > 2:
            i += 1
            continue
        i += 1
    return words[i:]


def _check_segment_words(words):
    words = _skip_wrappers(words)
    if not words:
        return None
    cmd = os.path.basename(words[0])
    if cmd in SHELL_CMDS:
        for idx, w in enumerate(words[1:], 1):
            if w in ('-c', '-lc', '-ic') and idx + 1 < len(words):
                return check_forbidden(words[idx + 1])
            if re.match(r'^-[a-z]*c[a-z]*$', w) and idx + 1 < len(words):
                return check_forbidden(words[idx + 1])
        return None
    if cmd == 'eval':
        return check_forbidden(' '.join(words[1:]))
    if cmd == 'git':
        rest = _skip_opts(words, GIT_VALUE_OPTS)
        if rest and rest[0] in ('push', 'merge'):
            return f'Pipeline lock: git {rest[0]} is forbidden'
    if cmd == 'gh':
        rest = _skip_opts(words, GH_VALUE_OPTS)
        if rest and rest[0] == 'pr':
            return 'Pipeline lock: gh pr is forbidden'
        if len(rest) >= 2 and rest[0] == 'issue' and rest[1] in FORBIDDEN_ISSUE_ACTIONS:
            return f'Pipeline lock: gh issue {rest[1]} is forbidden'
        # Everything else on GitHub may only be read
        if rest and rest[0] == 'api':
            if any(re.match(r'^(-X|--method|-f|-F|--field|--raw-field|--input)', w) for w in rest):
                return 'Pipeline lock: gh api may only read'
        elif rest and rest[0] not in ('search', 'help', 'version') and (len(rest) < 2 or rest[1] not in GH_READS):
            return f'Pipeline lock: gh {" ".join(rest[:2])} is forbidden'
    return None


def _split_segments(command):
    """Split shell command on &&, ||, ;, |, newlines, ( and ) outside quotes."""
    segments = []
    buf = []
    quote = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == '\\' and i + 1 < len(command):
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch == '\\' and i + 1 < len(command):
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch in (';', '\n', '|', '&', '(', ')'):
            seg = ''.join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            if ch in ('|', '&') and i + 1 < len(command) and command[i + 1] == ch:
                i += 2
            else:
                i += 1
            continue
        buf.append(ch)
        i += 1
    seg = ''.join(buf).strip()
    if seg:
        segments.append(seg)
    return segments


def check_forbidden(command):
    if not command:
        return None
    for sub in _substitutions(command):
        reason = check_forbidden(sub)
        if reason:
            return reason
    for seg in _split_segments(command):
        try:
            words = shlex.split(seg)
        except ValueError:
            if FALLBACK_DENY.search(seg):
                return 'Pipeline lock: forbidden git or gh command'
            continue
        reason = _check_segment_words(words)
        if reason:
            return reason
    return None


def check_read_guard(tool_name, args, cwd):
    if read_guard is None:
        return None
    if tool_name in ('read_file', 'view_file'):
        raw_path = args.get('Path') or args.get('AbsolutePath') or ''
        if not raw_path:
            return None
        path = os.path.join(cwd, os.path.expanduser(raw_path))
        lines = read_guard.lines_of(path)
        if not lines:
            return None
        start = args.get('StartLine')
        end = args.get('EndLine')
        if start is not None and end is not None:
            count = max(0, min(len(lines), int(end)) - max(1, int(start)) + 1)
        elif start is not None:
            count = max(0, len(lines) - max(1, int(start)) + 1)
        elif end is not None:
            count = min(len(lines), int(end))
        else:
            count = len(lines)
        if count > read_guard.MOST:
            return (
                f'{path} has {len(lines)} lines, and {count} of them would be read. '
                f'Read only the parts you need, at most {read_guard.MOST} lines at once '
                f'(set StartLine and EndLine). Its parts:\n' + '\n'.join(read_guard.outline(lines))
            )
        return None
    if tool_name == 'run_command':
        cmd = args.get('CommandLine') or ''
        for path, count in read_guard.asked('Bash', {'command': cmd}, cwd):
            if count > read_guard.MOST:
                lines = read_guard.lines_of(path)
                return (
                    f'{path} has {len(lines)} lines, and {count} of them would be printed. '
                    f"Print only the parts you need, at most {read_guard.MOST} lines at once: sed -n '120,170p'. "
                    f'Nothing of this command ran. Its parts:\n' + '\n'.join(read_guard.outline(lines))
                )
    return None


def main():
    payload = json.load(sys.stdin)
    tool_call = payload.get('toolCall') or {}
    tool_name = tool_call.get('name') or ''
    args = tool_call.get('args') or {}
    cwd = payload.get('cwd') or '.'

    # Hard locks run first so a read_guard error can never bypass them.
    if tool_name == 'run_command':
        reason = check_forbidden(args.get('CommandLine') or '')
        if reason:
            print(json.dumps({'decision': 'deny', 'reason': reason}))
            return 0

    try:
        guard_reason = check_read_guard(tool_name, args, cwd)
    except Exception:
        guard_reason = None
    if guard_reason:
        print(json.dumps({'decision': 'deny', 'reason': guard_reason}))
        return 0

    print(json.dumps({'decision': 'allow'}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        print(json.dumps({'decision': 'allow'}))
        sys.exit(0)
