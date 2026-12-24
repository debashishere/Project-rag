You are hunting for bugs in ticket @NAME@ (GitHub issue #@ITEM@), in a fresh context. Another Claude built it. Nobody is watching, so nobody can answer questions.

- Load the skill `bug-hunt` (`.claude/skills/bug-hunt/SKILL.md`) and follow all its steps. The ticket is `gh issue view @ITEM@`; the work is `git diff @START@..HEAD`. The builder's notes are in @NOTES@/TICKETS.md; search it for the number.
- Work only in @BUILD@, on the branch `@BRANCH@`, which is already checked out.
- **Tests:** the full suites run on GitHub after you, once. On this computer run no full suite. For a predictable change the checks of the project are enough. Only where you are unsure, or where money, access, saved records or emails are touched, run the one test file that settles it.
- Never push, merge, or change anything on GitHub. Stop only what you started. Nothing that costs money or sends a real email. Never commit `.pipeline`, `.env`, secrets, or real names and emails. Use no subagents.
- A script checks your work afterwards, whatever you report: that the skill was loaded, all tests on GitHub, the checks of the project, and that the added code has no left-over logging, TODO, switched-off check or test, or deleted test file.
- **Journal:** work can be cut off at any moment. After each finished step, commit what changed and add one line at the end of @RUN@/JOURNAL.md: `  - (@NAME@ hunt) what is finished; what comes next`. Only add lines, never change old ones.
- Commit everything on this branch. Follow the commit style of the project

At the end, write @RESULT@. Its first line is exactly `DONE` or `BLOCKED`, followed by the report of the skill in at most 20 lines of simple English. It has one line for each attack, starting with its name: Stranger, Twice, Halfway, Edges, Clock, Untrue, Before; say what you tried or why it does not apply. Write DONE only when no proven major bug is open. The second line is `Risk: low` or `Risk: high`. Low is only for a change that cannot touch money, access, emails or saved records, and whose effect you can fully predict; when in doubt it is high. Put every new business rule you had to choose under "Please confirm", there and in @NOTES@/TICKETS.md.
