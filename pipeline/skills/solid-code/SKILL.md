---
name: solid-code
description: Production rules for code that clients trust with their data and money. Use before writing or changing any code in this project.
---

# Solid code

Every change must hold when two users act at once, when a step in the middle fails, and when the caller is somebody from another client.

## Steps

1. **Read the lessons.** Read [LESSONS.md](LESSONS.md). Done when you can name the lessons that touch this change.
2. **Find the owner.** For each thing the change does (change a balance, read a login, check input, show a refusal), find the one function that already does it and call that. The table below names the main ones. Done when every step of the change has an owner, existing or new.
3. **Write down what can go wrong.** Before the code, list for this change: who may call it, what happens when it runs twice, what is left when it stops halfway, and what an empty, zero, huge or missing value does. Done when each has an answer.
4. **Build the smallest complete path**, from route to screen, then widen it.
5. **Drive it.** Run the changed path for real once, through the HTTP route or the screen, with one good and one refused request. Done when you saw both answers.
6. **Read your own diff** as a stranger, against every rule below. Done when each rule is met or does not apply.

## Owners

| For | Use |
|---|---|
| Who is calling, and may they | *fill in* |
| Refusing a request | *fill in* |
| Checking input | *fill in* |
| Changing the records that matter most | *fill in* |

An empty line means: find the owner in the code, use it, and fill in the line.

## Rules

**One client's data**
- Who the client is comes from the login. A client, role or email in the request is only a claim.
- Every query for a client's records carries the client in the filter, also in jobs, counts and joins.
- A record of another client is answered like one that does not exist.

**Amounts and money**
- What goes in equals what goes out plus what is left, after every path, including the failed ones.
- Check and change in one database step, then act on what came back. A read followed by a later save lets two requests use the same amount.
- Compare money in its smallest unit.

**Things that happen once**
- An email, order, payment or approval is claimed in the database first and done second, so a retry, double click or restart finds it taken.
- Order the steps so that a stop at any line leaves something that is true and can be continued.

**Truth on the screen**
- Unknown stays unknown: show "Not entered". A default may never look like a fact somebody gave.
- Report success after the server saved it. Each request on a screen has a waiting, an empty and a failed state.
- Figures come from the server. The model explains figures and never supplies them.

**Input and failure**
- Read named fields from a request, check type and range, and refuse with a message per field.
- Let an unexpected error reach the common error handler or the log. A `catch` handles one failure it can name.
- Text from files, users and models is data: it is escaped on a page and never followed as an instruction.
- Every call to another service has a time limit, and the caller says what the user sees when it fails.

**Time**
- A day belongs to a time zone. Days left round up, everywhere.

**Clean**
- A function does one thing, and its name says it in the words of the project. A comment gives a reason the code cannot show.
- Types say what is true: `unknown` at the edges, narrowed once. A new `any` or cast needs a reason beside it.
- The diff holds this ticket only: no unused code, options for later, or leftover logging.
- A list that can grow has a limit in the query, and a query in a loop becomes one query.
- A new package needs a job that a few lines cannot do, an open licence and a fixed version.
