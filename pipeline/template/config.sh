# The settings of this project for pipeline.sh. This is a bash file. Commands run in the build folder.

# The branch the first ticket starts from. It must hold the two skills and the GitHub test workflow
BASE=main

# A second folder of your project. The work happens there, so your own folder stays free
BUILD=$MAIN-build

# Installs the packages, once
INSTALL='npm ci'

# Fast checks after each session, side by side, such as types. All must pass
CHECKS=('npx tsc --noEmit')

# Prints one number, the lint warnings of today. A ticket may not raise it. Empty: no lint check
LINT_COUNT=''
# LINT_COUNT='npx eslint . -f json | python3 -c "import json,sys; print(sum(len(f[\"messages\"]) for f in json.load(sys.stdin)))"'

# Where the code is. New code there may hold no leftover logging, TODO or switched-off check
CODE_PATHS=(src)

# Files where a mistake hurts a client, as a pattern. A ticket that touches them is tested at once.
# Empty: every ticket is tested at once
RISKY=''
# RISKY='(auth|payment|order)|^src/(models|db)/|package(-lock)?\.json$|^\.github/'

# So many safe tickets are tested together
BUNDLE=3

# So many tickets that follow each other share one bug hunt. 1: each ticket gets its own.
# More saves time and usage; a bug is found later, so keep it small
HUNT_GROUP=1

# Which CLI runs each session: claude, agy (Antigravity), or auto: Claude until CLAUDE_UNTIL percent (90) of its limit
# are used, then Antigravity until the limit is new. Optional MODEL picks a model for agy
ENGINE=claude
# With auto: the tickets that only Claude builds. It also does every bug hunt and the tests, Antigravity builds the others
#CLAUDE_ONLY='12|40-.*'
MODEL=''
# A command that tells you when auto changes to Antigravity; $1 is the message
# NOTIFY='osascript -e "on run a" -e "display notification (item 1 of a) with title \"Pipeline\" sound name \"Glass\"" -e "end run" "$1"'

# The name of the test workflow on GitHub (its line "name:")
WORKFLOW=Tests
