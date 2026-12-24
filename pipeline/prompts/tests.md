You are testing a group tickets in a fresh context: @GROUP@ (GitHub issues). They were built without new tests. Nobody is watching, so nobody can answer questions.

- Work only in @BUILD@, on the branch `@BRANCH@`, which is already checked out and holds all the work. The notes on each ticket are in @NOTES@/TICKETS.md; search it for the numbers.
- For each ticket, read `gh issue view <number>` and check every acceptance criterion against the code. Write few, meaningful tests at two places: where a request comes in, and what the user sees. Prove that each test can fail by breaking the code for a moment.
- Test first what could hurt a client: another client's data, amounts counted twice, something sent or changed without approval.
- Load the skill `solid-code` (`.claude/skills/solid-code/SKILL.md`). Fix every fault you find, with its test, and add its lesson as step 7 of the skill `bug-hunt` says.
- On this computer run only the test files you write or change. The full suites run on GitHub after you.
- Never push, merge, or change anything on GitHub. Stop only what you started. Never commit `.pipeline`, `.env`, secrets, or real names and emails. Use no subagents.
- A script checks your work afterwards, whatever you report: that the skill was loaded, all tests on GitHub, the checks of the project, and that the added code has no left-over logging, TODO, switched-off check or test, or deleted test file.
- **Journal:** work can be cut off at any moment, and the next Claude knows only what is written down. After each finished part, commit it and add one line at the end of @RUN@/JOURNAL.md: `  - (@NAME@) what is finished; what comes next`. Only add lines, never change old ones.
- Commit everything on this branch. Follow the commit style of the project

At the end, add the results to @NOTES@/TICKETS.md. Then write @RESULT@. Its first line is exactly `DONE` or `BLOCKED`, followed by at most 10 lines in simple English: tests passed and failed with numbers, faults found and fixed, what is still open. Write DONE only if everything passed.
