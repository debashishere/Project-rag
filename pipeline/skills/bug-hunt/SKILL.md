---
name: bug-hunt
description: Hunt major bugs in finished work, prove each one by running it, fix it, and record the lesson. Use after a ticket is built and before it counts as done.
---

# Bug hunt

Somebody else built this and believes it works. Assume a **major bug** is in it. A major bug is one that can: show or change another client's data; lose, double or invent records, amounts or money; send, order or approve something twice or without approval; tell the user something untrue; lose saved work; or break a screen or job that worked before.

## Steps

1. **Know the claim.** Read the ticket, the diff from the given start commit, and [the lessons](../solid-code/LESSONS.md). Done when each acceptance criterion points to the lines that meet it. A criterion without lines is a finding.

2. **Follow the change outwards.** For every changed function, field, route and status, find all callers and readers in all parts of the project, jobs included. Done when each one still works with the change, or is a finding.

3. **Attack.** Go through every line of this list, and write down for each what you tried, or why it does not apply:
   - **Stranger**: another client, a user with fewer rights, nobody signed in; an id of somebody else in each field that takes one
   - **Twice**: double click, two requests at once, a retry, the same file again. The server must hold by itself: the same request sent twice that acts twice is a major bug, whatever the button does
   - **Halfway**: a stop or failure after each step that saves or sends
   - **Edges**: none, one, very many; zero, negative, fraction, missing, very long; a record that is finished, expired or deleted
   - **Clock**: late evening, another time zone, the last day, a job that runs late
   - **Untrue**: what the screen says when the request fails, is slow or returns nothing
   - **Before**: the features that used the same code before this change

4. **Prove.** Turn each suspicion into the smallest run that settles it: a request, a small script or one test file against throwaway data. It is a finding when you have seen it go wrong. A suspicion you cannot run is reported as "not proven", with the reason.

5. **Fix.** Fix each proven major bug at its owner, so that every caller gets the fix. Keep the proof as one regression test that fails without the fix. Then load `solid-code` and check the diff against its rules; fix a broken rule when it can cause a major bug, and list the rest.

   Take the smallest fix that closes the bug. When it needs a business rule that the ticket does not give, choose the one that refuses rather than guesses, and report it under "Please confirm".

6. **Check again.** Run the regression tests you wrote and the checks of the project. The full suites run on GitHub after you. Done when they pass and the attacks that found bugs now fail to.

7. **Learn.** For each proven bug whose class is missing from the lessons, add one line there: the class in bold, what happened, what to do. When the class is there already, sharpen that line. Keep the file under 30 lessons by merging the closest two.

## Report

One line for each finding: what goes wrong for the user, where, fixed or open. Then the attacks tried. "No major bug found" is a good result when step 3 is complete.
