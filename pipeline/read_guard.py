#!/usr/bin/env python3
"""Runs before each command of a session. A long code file is not printed whole: the answer is its outline with line numbers.
Printed code is by far the largest part of a session's context. When anything is unclear, the command is allowed."""
import json, os, re, shlex, sys

MOST = 250
CODE = re.compile(r'\.(tsx?|jsx?|mjs|cjs|py|go|rs|java|kt|rb|php|cs|swift|vue|svelte|css|scss)$')
NAMED = re.compile(r'^(?:\s{0,4})(?:export |default |async |public |private |protected |static )*'
                   r'(?:(?:function\*?|class|interface|type|enum|def|func|fn)\s+\w+|(?:const|let|var)\s+\w+[^=\n]*=\s*(?:async\s*)?(?:\(|function|\w+\s*=>|React)|(?:describe|it|test)\(|\w+\.(?:get|post|put|patch|delete)\()')


def lines_of(path):
    if not CODE.search(path) or not os.path.isfile(path):
        return []
    with open(path, errors='ignore') as file:
        return file.read().split('\n')


def outline(lines):
    found = [f'{n}: {line.strip()[:90]}' for n, line in enumerate(lines, 1) if NAMED.match(line)]
    return found if len(found) <= 60 else found[:60] + [f'... and {len(found) - 60} more, see: grep -n']


def asked(tool, data, folder):
    """Every file that would be printed, with the number of lines."""
    if tool == 'Read':
        path = os.path.join(folder, data.get('file_path', ''))
        yield path, min(len(lines_of(path)), data.get('limit') or MOST * 100)
        return
    command = data.get('command', '')
    if '<<' in command:
        return
    for step in re.split(r'&&|\|\||;|\n', command):
        first, *piped = step.split('|')
        try:
            words = shlex.split(first)
        except ValueError:
            continue
        if words[:1] == ['cd'] and len(words) > 1:
            folder = os.path.join(folder, os.path.expanduser(words[1]))
        if piped or '>' in first:
            continue
        files = [os.path.join(folder, os.path.expanduser(w)) for w in words[1:] if not w.startswith('-')]
        if words[:1] == ['cat']:
            for path in files:
                yield path, len(lines_of(path))
        elif words[:2] == ['sed', '-n']:
            wanted = sum(max(0, int(b) - int(a) + 1) for a, b in re.findall(r'(\d+),(\d+)p', words[2] if len(words) > 2 else ''))
            for path in files[1:]:
                yield path, min(wanted, len(lines_of(path)))


def main():
    call = json.load(sys.stdin)
    for path, count in asked(call.get('tool_name'), call.get('tool_input') or {}, call.get('cwd') or '.'):
        if count > MOST:
            lines = lines_of(path)
            print(f'{path} has {len(lines)} lines, and {count} of them would be printed. Print only the parts you need, at most {MOST} lines '
                  f"at once: sed -n '120,170p'. Nothing of this command ran. Its parts:\n" + '\n'.join(outline(lines)), file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    try:
        code = main()
    except Exception:  # A mistake in here must never stop a session
        code = 0
    sys.exit(code)
