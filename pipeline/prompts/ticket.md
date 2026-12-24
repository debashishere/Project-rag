You are building one ticket in a fresh context: GitHub issue #@ITEM@. Nobody is watching, so nobody can answer questions.

- Work only in @BUILD@, on the branch `@BRANCH@`, which is already checked out and holds all earlier work.
- Notes are in @NOTES@. Read `gh issue view @ITEM@` first, then only the code it touches. Search @NOTES@/TICKETS.md for the number of a ticket this one depends on.
- Use the words of the project: read its glossary or README when there is one.
- **Before writing any code, load the skill `solid-code`** (`.claude/skills/solid-code/SKILL.md`) and follow its steps. Another Claude will hunt for bugs in your work with the skill `bug-hunt`.
- Build the ticket completely, every acceptance criterion. Keep the code small and like the code around it.
- **Tests:** the full suites run on GitHub after you, once. On this computer run no full suite. For a predictable change the checks of the project are enough. Only where you are unsure, or where money, access, saved records or emails are touched, run the one test file that settles it. Do not write new tests now; they are written after a group of tickets. Correct an existing test only when the ticket changes what it checks, and say so in your notes.
- Where the ticket leaves a choice open, take the recommended or simplest option and write it down. Points marked "Assumed" count as agreed for building.
- Never push, merge, or change anything on GitHub. Stop only what you started. Nothing that costs money, sends a real email or cannot be undone. Never commit `.pipeline`, `.env`, secrets, or real names and emails.
- Use no subagents.
- A script checks your work afterwards, whatever you report: that the skill was loaded, all tests on GitHub, the checks of the project, and that the added code has no left-over logging, TODO, switched-off check or test, or deleted test file.
- **Journal:** work can be cut off at any moment, and the next Claude knows only what is written down. After each finished part, commit it and add one line at the end of @RUN@/JOURNAL.md: `  - (@NAME@) what is finished; what comes next`. Only add lines, never change old ones.
- Commit everything on this branch. Follow the commit style of the project

At the end, add a short section for #@ITEM@ to @NOTES@/TICKETS.md: branch, what was built, choices made, which tests still have to be written, and what to tell the user. Then write @RESULT@. Its first line is exactly `DONE`, `DONE no code` or `BLOCKED`, followed by at most 8 lines in simple English: what works now, choices made, what is still open. Write DONE only if every acceptance criterion is met; otherwise BLOCKED with the reason. One exception: when only a text on GitHub is missing, put the text in @RUN@/to-post/@ITEM@.md, with the issue number in its first line, write DONE and name it as open. the user decides about posting it.
