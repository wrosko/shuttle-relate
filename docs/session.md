# The live session in detail: page, terminal, other data

The [README](../README.md) has the four commands that start it. This file has the rest: what
the page shows, the terminal session and its commands, cost, errors, and the other data sets.
How the session was checked, and where it falls short: [live-demo.md](live-demo.md).

## The page

`shuttle try --web` serves one page on your machine and opens it. The page shows three
things: the company's data on the left, the current question with its answer on the right,
and one line about the memory under it. The left panel's title is a switch, "<data title> |
Memory": the same panel shows either the data or the memory as a graph. The black band on top has the next suggested
question and "Run". Run it and a real agent answers through shuttle's tools. Nothing is
recorded or scripted: the models are called each time, so wording and timings differ from
run to run.

The data is drawn as its schema: one circle per kind of thing, sized by how many there are,
and one arrow per kind of relationship. When a statement runs on the data, the labels and
relationships it names light up, numbered in the order it names them. On a miss, a rail
lights Memory, Data, Answer as each happens, the seconds tick, and the rows land. The query
the agent taught drops into the memory line as a mark.

The memory graph shows what the store holds: stored queries (squares), stored conclusions
(diamonds), the questions that were asked as them, the agents that asked, and the data
fields each stored query reads (rings). Answers, evidence and steps fold into a count on the
stored query and into its popover. The page shows the data while a query runs on the data and
switches to Memory for "Why this answer", a correction, a hit and a newly stored query; a
click on Data or Memory is a choice that holds until the next question. On a hit the path
lights from the asker through the question to the stored query and its fields.

When another agent asks the same thing in other words, the page shows the match: the new
question, "same as", the stored question, who taught it and how often it was reused. Under it,
struck through, is what this answer did not have to do, counted against the question that
taught it: lookups, queries written, checks, model turns, statements on the data.
A quiet "how it matched" link under it opens numbered stages: Search, Judge, Values, Run,
Check and Path, each with the numbers it recorded. One click further, Search (when an index
search ran), Run and Path show the exact Relate statement with Copy; Judge, Values and Check
are model decisions and show what was recorded (choice, p, the other options, model, decision
id). An answer from a stored conclusion adds the conclusion's stages after the stored-query
search found none: Search (the conclusion search statement), Judge (`finding_fits`), Fresh
(its queries run again) and Serve. "Why this answer" shows the same stages. A stage that was
not recorded is left out. When the words have more than one reading, a tag says whose this one is ("your
reading: plan tier", "everyone's reading: ...") and a quiet line says how another agent reads
it. "Wrong reading?" asks "for <agent>" or "for everyone".

| Colour | Means |
| --- | --- |
| violet | "Worked out now": the agent wrote this query |
| green | "From memory": a stored query or stored conclusion was used |
| plum | "Corrected": a person said a stored query was wrong |
| amber | "Changed": the data was written to, or an answer differs from last time |

Every answer row opens to the records behind it, read from the store at that moment. On the
company data an overdue invoice has a "Mark paid" button: it changes that record in the
session's working copy. "Ask again" then runs the same question; when the stored query's rows
differ from what it gave before, the answer is "Changed", with the old figure struck through
beside the new one.

![An answer row opened to the invoice records behind it, each with "Mark paid"](img/live-popover.jpg)

Everything else is one click away. "n of N" on the band opens every suggested step, the money
spent and the theme button; any step can be run, in any order, but each uses what the earlier
ones put in the memory, so top to bottom shows the most. "Ask your own" opens a box for your
own question. A data circle opens its live count and three records. The memory line opens
into the list of stored items. "Query" opens the Cypher that ran and the command that runs it
again on the session's data file:

```sh
uv run shuttle store query data/live/company.rl '<the query>' --params '{"p1": "overdue"}'
```

`shuttle store query` opens the file read-only and prints the rows; it works while the page
is running. The page is light by default. Its design rules (the layout, what each motion and
colour means, the wording) are in [page-design.md](page-design.md), which follows the
[DESIGN.md format](https://github.com/google-labs-code/design.md). Where each motion on the
page comes from in the code: [live-demo.md](live-demo.md#the-page).

## The terminal session

`uv run shuttle try` (without `--web`) is the same session in the terminal: Enter runs the
next step, and there are commands for the rest. A correction in your own words
(`/correct TEXT`) is in the terminal session only; the page runs the suggested one.

| In the terminal session | Does |
| --- | --- |
| Enter | on an empty line: the next suggested step (`/tour` lists them); a line of only spaces does nothing |
| `/as NAME[@TEAM]` | ask as another agent: a new conversation that shares only the memory (with `@TEAM`, it also gets that team's readings) |
| `/why` | the path from the last answer to its stored query, its checks and its fields |
| `/relate [N]` | the Relate statements the memory ran for step N of the last answer, to read or paste into a Relate shell |
| `/memory` | what the memory holds now: stored queries, who used them, stored conclusions |
| `/correct TEXT` | say what is wrong with the stored query behind the last answer |
| `/correct --for me TEXT` | keep your own reading of the words; everyone else keeps the stored query (`--for team`, `--for everyone`; see the README, "The same words, read two ways") |
| `/change [CYPHER]` | change the working copy of the data (no argument: the largest debtor pays) |
| `/cost`, `/mcp`, `/quit` | spend so far; how to use this memory from Claude Code; end |

Each agent is a separate model conversation. The only thing they share is the memory.

Step 2 of one run, as the terminal session prints it (the page shows the same match, query,
rows and verdict):

```text
[finance-agent] Who owes us money on overdue invoices?
  [1]   3.5s  asked the memory for a stored query: found; run on the data now: 26 rows
         The stored query for "Which customers have overdue invoices, and how much does each
         owe?"
         trust medium: verified by result-check of a query taught by support-agent
         MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]
         ->(i:Invoice {status: $p1}) RETURN c.id AS customer_id, c.name AS customer, count(i)
         AS overdue_invoices, round(sum(i.amount)*100)/100 AS total_owed ORDER BY total_owed
         DESC
         with $p1 = overdue
         customer_id  customer                overdue_invoices  total_owed
         CUS-00007    Lantern Freight Ridge   2                 10,698.80
         CUS-00008    Nettle Holdings Summit  1                 8,624.00
         ... 26 rows in all
  [2]   3.5s  asked the memory for a stored conclusion: none stored on this

       answer
         Lantern Freight Ridge owes the most on overdue invoices, 10698.8 across 2 invoices,
         followed by Nettle Holdings Summit at 8624.0 and Umber Energy Harbor at 5446.8. ...

   answered from memory (working it out took 6.8 s) · 5.4 s · agent $0.0005 + memory judgments $0.0002
   the memory graph ran 101 Relate statements for this, 87 ms in all
```

A longer transcript: [live-demo.md](live-demo.md#parts-of-one-run).

## Your own questions

Type anything about the data under "Ask your own" (or at the terminal prompt), and pick who
asks. Three that work on the demo company are offered under the box: `Which services had the
most incidents?`, `How many customers are on each plan tier?` and `Which team owns the most
services?`. After step 1 or 2, the follow-up `and which of them are in EMEA?` continues the
same agent's conversation. Then pick another agent (`/as another-agent` in the terminal) and
ask one of them again in your own words (`How many customers do we have per plan tier?` came
from memory when we tried it). Not every question ends in a stored query: when the check of
the rows does not pass, the session says the query was kept as an unverified example and will
not be served.

## More to try

The steps panel ("n of N") has a second tab, "More to try": 16 to 23 further questions per data
set, each one click to run, under what should happen against the memory the tour left behind.
"Other words" and "Other value" (the same question with another region, year or state)
should come from memory; "Near miss" looks like a stored question but asks something else and
should be worked out; "New" is worked out and stored, and an "Other words" item follows it, so
you can make a hit of your own; "Limits" asks what the data cannot answer, or to write. Each
item names its asker, never the one that taught the question it depends on. One that depends
on a question not asked yet is dimmed, with "after: step 1" or "after: <the question in a few
words>"; it still runs. Once run, an item shows its verdict and seconds, and the tab counts
how many came from memory ("5 of 8 from memory"). "Run all N · about $X" on the tab runs every
item not run yet, in list order, one after another, with 1.5 s between results; "Run the
rest" on the tour tab does the same for the steps left, the correction, "why" and data-change
steps included, each exactly as its own click runs it. A row that depends on an example question under
"Ask your own" gets that question asked first, as its button would. "Stop" ends a batch after
the question under way. A batch also stops on an error, when the budget is spent, or at a tour step that
cannot run yet; the data-set switch waits for it. The estimate counts measured averages
($0.0016 a tour step, $0.0018 a question worked out, $0.0006 one from memory); when the
budget has less left, the button says so and runs what fits. The batch runs in the server, so
a reloaded page shows it going on and never runs an item twice. The list is one click away
everywhere: "More to try" beside "n of N", a row in "Ask your own", and, when the tour is
done, the band's main button and a "Run all · Pick one" row above the last answer. The lists are `Tour.tries` in
[`tours.py`](../src/shuttle/session/tours.py); every item was run live in order, three times
after the full tour and once from an empty memory, before it was kept. Like the tour, an
item can still come out otherwise in a given run: the verdict on the item is what happened.

## Cost

All ten steps cost $0.012 to $0.014 in every full run made, in the terminal and on the page
(59 to 66 seconds of waiting); one question is $0.001 to $0.004. The session stops at $1.00
(`--budget`): once it has spent that, no model turn or tool call starts, so only the one call
running when the budget is reached can pass it, by what that call costs. The agent pays for
its own tokens on the Anthropic key; each judgment by the memory costs about $0.0001 on the
OpenRouter key.

## When something is wrong

You get one line that says what to do, in the terminal and on the page: a key that is missing
(every missing key is named, with the keyless command, `uv run shuttle demo setup && uv run
shuttle demo run`) or rejected (checked before the first question, at no cost), a key that is out of credit or
over its limit (at the first call that needs it), a file that is open in another process (a
Relate file admits one connection, so stop `shuttle ui` or an MCP server that uses the same
file), or a port that is taken (`--port`). `uv run shuttle doctor` says which keys are set,
never their values, and whether `shuttle try` is ready ("try        ready", or which key to
add); its lines under "optional" are about the keyless recording and can be
ignored for `shuttle try`. `uv run shuttle try --dry-run` prints what would be used and calls
nothing.

## Other data

The switch at the top left of the page ("Company · Retail · NTSB") changes data set without
stopping the session. The first time a data set is chosen, its working copy is built and its
memory starts empty ("Loading Retail…", a few seconds); after that, each keeps its memory,
history, step and answers for as long as the process runs, and switching back shows it as it
was left. The budget and the money spent are one for all of them. The switch waits while a
question runs. `--data` chooses where the page starts; with `--store` or `--memory` there is
no switch (those files are the session), and `--keep` applies to the data set you start on.
Each data set's files stay open until the session stops; Ctrl-C closes them all.

`uv run shuttle try --web --data ntsb` runs the same session on real public data: one year
(2022) of the US NTSB aviation accident database, as published, with its coded column names
(`ev_highest_injury`, `far_part`). It has five suggested steps and no correction or
data-change step. `--data retail` is three months of a real UK gift wholesaler's invoices (UCI
Online Retail II, cancellations kept as published), with all five kinds of step:
"best-selling" read as units, then corrected to revenue; a conclusion about which big
customers cancel most, flagged after a cancellation is recorded.

`uv run shuttle try --web --store yours.rl --memory memory.rl` runs it on your own Relate
store, opened read-only; only `memory.rl` is written. The page starts from an empty memory
every time (the last one is moved to `<name>.previous.rl`); `--keep` goes on with the memory
and the data copy of the last session, and the page then says "kept from earlier". In the
terminal session the memory is kept unless you pass `--fresh`.

The demo company is synthetic ([data/README.md](../data/README.md)): it is small enough to
read, has business questions anyone recognises, has one built-in ambiguity ("Enterprise"), and
its working copy can be changed without falsifying anything real.
