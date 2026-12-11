# The live session: `shuttle try`

`uv run shuttle try --web` is the demo: a page on your own machine where a real agent answers
questions through shuttle's tools and every step is shown as it happens. `uv run shuttle try`
is the same session in the terminal. This document says how it is built, shows parts of one
run, and records how it was checked and where it falls short. The commands and what you need
are in the [README](../README.md#run-it).

## The page

One command starts a local server (`127.0.0.1` only, port 8766) and opens the page. Its design
rules are in [page-design.md](page-design.md). The page follows one rule: at
any moment the screen shows three things, a graph on the left (the data, or the memory, with a
switch between them), the current question with its answer, and one
line about memory. Everything else is behind a click.

- **The band** on top: "shuttle", "Next" with the next suggested question, "Run", "n of N"
  (a panel with every suggested step under two-word group names, the money spent, the budget
  and the theme button) and "Ask your own" (who asks, a text field, three example
  questions).
- **The data** (left): the store's schema as a free-form graph, one circle per label sized by
  its count, one arrow per relationship type. It is read from the store when the session
  starts and again after a write. A click on a circle shows its count and three records, read
  from the store at that moment. A one-line key under it: a circle is "a kind of record,
  sized by count"; a numbered path is "what this query touched". The path the last question
  lit stays lit until the next question starts. Relationship names are nudged off the circles
  and off each other.
- **The memory graph** (same panel). The panel's title is a switch, "<data title> | Memory",
  with a count beside it ("N stored queries · N conclusions · N questions"; "queries" when
  the panel is narrow). The Memory view is a force-laid-out graph in the data graph's style:
  hairlines, halo labels, positions kept between updates, a short glide when new nodes
  arrive. Nodes: stored query (square), stored conclusion (diamond), question (small dot;
  its label shows when lit or hovered), asker (dark tag) and a data field a stored query
  reads (ring; shared between stored queries). Answers, evidence, decisions and steps are not
  nodes: they are counted on the stored query ("N×" answers) and listed in its popover. More
  than six questions on one stored query fold into "+n questions". Lines are real
  relationships (`PHRASING_OF`, `USES`, `CORRECTS`, `SUPERSEDES`, `ALTERNATIVE_TO`,
  `READS_AS`) or a run of them through a folded node, named with the run ("GOT › ASKED_BY",
  "GOT › FROM_QUERY › INSTANCE_OF"). A name shows only on a lit line. Lit: a new stored query
  in indigo with its fields; on a hit asker, question, stored query and fields in green (amber
  when the conclusion is stale); on a correction the new stored query in plum, the old one
  hollow, `CORRECTS` and the re-run questions; a replaced conclusion and `SUPERSEDES` in
  amber; `READS_AS` and `ALTERNATIVE_TO` on a scoped reading. A legend sits under it. A click
  on a node opens its details.
  The view shows the data while a query runs on the data, and switches to Memory for "Why
  this answer", a correction, a hit and a newly stored query. A click on Data or Memory is a
  choice that holds until the next question.
- **The question** (right): who asks, the question, for a suggested step a one-line caption
  (the first sentence of what the step is about), and on a miss a rail of three stations,
  Memory, Data, Answer, each with one fact ("miss", "N statements", "26 rows"). A small grey
  line says what is being done while the seconds tick ("Looking in memory", "Querying the
  data", "Storing the query"; "Checking it still holds" while a stored conclusion's queries
  run again). At the end it is replaced by the verdict and the measured seconds, with the
  cost and a "Query" button beside it. The caption is the tour step's `caption` (at most
  eight words), else the first sentence of what the step looks for; a correction's title is
  short ("Correct it: enterprise = plan tier") with the full text one click away.
- **The answer**: under the verdict, the agent's written answer in a section headed "In
  words": three lines, "more" and "less" in place; the header folds it away, and that choice
  is kept for the session. Then the answer rows, as many as fit, under quiet column heads,
  with "+n more" in the foot. The large figure on a row is the last column that holds a
  measure; ids, codes and years are not measures. A cell that holds a list of maps reads "3
  items" and its row's chevron opens a small table of them under the row; a list of plain
  values is joined with commas. Nothing is shown as JSON. When an answer has no rows, or its
  rows mostly hold such lists, or it stored a conclusion, the written answer comes first and
  the rows are behind a "rows" link. An answer that stored a conclusion lists "N queries,
  kept as steps" with the step titles. Under the verdict, an answer whose query has equality
  filters says how it read the question: "read as  segment = Enterprise · status = overdue".
- **A stored conclusion out of date**: when a stored conclusion is found, its data has changed
  and the agent works the answer out again, the verdict is "Conclusion out of date" in
  amber, with the memory's line on what differed under it, then the new answer.
- **A correction** starts from the answer: "Wrong reading?" on the "In words" header opens a
  box, "What did you mean?" (the suggested step 6 sends a prepared one). The rail is replaced
  by a before/after block: the phrase at issue in quotes; "read as" with the old reading and
  the old figure struck through; "now" with the new reading and the new figure in plum;
  "unverified, not served" when the corrected query did not pass its check; then "N earlier
  answers re-run", each with the asker's tag and old → new figure. The readings come from the
  server (`web.correction`): the equality filters only one of the two stored queries has, else
  the two fields the memory's own note names, else the person's text. The verdict is
  "Corrected". After it, a hit on the corrected query says "Corrected by X" where it said
  "taught by X".
- **On a hit** the rail is replaced by the match: the new question, "same as", the stored
  question it matched, "taught by X · when" and a chip that names the stored item that served
  the answer, "stored query" ("answered by" and "stored conclusion" for a conclusion). While
  the answer runs, the match says "in use"; once it is served it says "reused N×", and N
  includes this use. Under it, struck through, what this answer skipped compared with the
  question that taught the stored item, and "N statements run, M skipped".
  A quiet "how it matched" link opens the stages (below). When the words have several
  readings, a tag shows whose this is ("your reading: ...", "<team>'s reading: ...",
  "everyone's reading: ...") and, when other askers read them differently, a quiet line such
  as "ops-agent reads it as plan tier". The "Wrong reading?" box offers "for <asker>" or
  "for everyone" (default everyone); "for me" sends `/correct --for me TEXT`.
- **How it matched** ("Why this answer", or the link under a hit): numbered stages in the
  right column. Search: "no index search · all N to the judge" when few stored queries are
  held, else the fused index search (arms text, vector, graph via fields; the vector is a
  hashed bag of words, a word-overlap vector, not a semantic embedding) and the top three
  candidates with their fused rank. Judge: fits, p, model, and the runner-up or "none" with
  its p. Values: each `$param = value`, where it came from, p. Run: rows and milliseconds.
  Check: p and passed, or "skipped · p ≥ threshold". Path: the
  `SHORTEST` or variable-length path statement and its milliseconds. Search, Run and Path
  open to the exact Relate statement, with Copy; Judge, Values and Check open to the decision
  as recorded. A stage that was not recorded is left out. A live session searches
  the index from the second stored query on (`SESSION_TEACH`, `shortlist_above=1`); below that
  the judge sees every stored query. This fix also removed a stray spend-read statement from
  every step's trace.
- **The memory line** (foot of the right column): "Memory · N stored · reused M×", one mark
  per stored item (a square for a stored query, a diamond for a stored conclusion), and, for
  an item just stored, who taught it and who reused it. A one-line key under it names the
  marks: square, diamond, and only the states present (in use, corrected, changed,
  unverified, replaced). A chevron opens the shelf: the stored items, newest first, in a box
  that scrolls with a visible scrollbar. A corrected stored query shows as "Corrected", and
  the query it replaced sits struck through and indented under it, state "replaced"; a
  replaced conclusion sits under its successor the same way. The page starts from an empty
  memory unless the session was started with `--keep`; then the line adds "kept from
  earlier".

![A first question worked out on the data](img/live-worked-out.jpg)

What each motion means, and where it comes from:

| On the page | Comes from |
| --- | --- |
| Labels and arrows light on the data graph, numbered | Each statement run on the data is recorded as it runs (`graph/trace.py`, `watch`) and sent as a `data` event. `graph/touched.py` reads its text for the labels and relationship types it names, in order, checked against the schema. |
| The colour of that path | The tool that ran the statement: a query the agent wrote (`run`, `remember`, `note`), a stored query or conclusion run again (`ask`, `find`), a correction (`recall`), a write. |
| A label flashes grey, no number | A value lookup: the memory reading the distinct values of one field to match a word in the question. Counted apart from queries. |
| A label marked "Changed" with a dashed ring | The statement's `SET`, `CREATE`, `MERGE` or `DELETE` names a variable with that label. |
| The line that says what is being done, and the ticking seconds | A `doing` event, sent when a tool call starts, with its stage (`memory`, `data`, `stored`). After a stored conclusion is found, the statements that follow read "Checking it still holds" until the agent writes or stores a query of its own. |
| The lit path stays after the verdict | Nothing clears it until the next question starts; a new question clears the graph first. |
| A rail station fills, with its fact | The `memory` event at the end of a tool call carries a `stage` (`session/graphview.py`, `stage`): what it used, added and changed in the memory graph, and whether an `ask` or `find` was a hit. Rows come from the `step` event. |
| The match, on a hit | The stage's `used` stored item; at the end, `closing`'s `match` names the item that served the answer. The shelf entry for it (`graphview.shelf`) gives who taught it, how often it was reused (this use included) and its state. |
| The struck-through skipped chips | `closing` carries `figures` for this question (`session/web.py`, `figures`: statements on the data, lookups apart; tool calls by name; model turns) and `match.taught`, the figures the session kept when the stored item was stored. The chips are the differences above zero. |
| A mark drops into the memory line | The stage's `added` list holds a stored query or conclusion. |
| The verdict word | `closing`'s `source`; "Corrected" when the question ran a correction; "Changed" when `rows_changed` is set; "Conclusion out of date" when a `find` flagged the stored conclusion and the answer was worked out again. |
| The memory's line on what differed | The `CHANGED:` line of the `find` step's `lines`. |
| "read as" under the verdict | The `step` event's `filters`: the equality filters of the query that answered (`records.filters`), as "field = value". |
| The memory graph | The `memory` events' nodes and relationships (`add_nodes`, `add_edges`, `change`) and `shelf`, kept on the page across the session; the lit path comes from the stage's `used` list and `trace_edges`. The `why` event's `path` lights the path "why" read. |
| The stages of a match | The `match` list on the ask `step` event and the `why` event (`session/matchview.py`): `{key, label, fact, statement?, ...}` per stage, built from what `shuttle.matchlog` recorded while the step ran and from the step's own statements. Nothing is reconstructed afterwards. |
| The reading tag and "reads it as" | `readings` on the ask `step` event and on `closing`: `reading_for`, `reading_label`, `readings`, `other_readings` (`template_id`, `reading`, `held_by`), `reading_note`, `said`. |
| The correction block | The `step` event's `correction` (`web.correction`): the phrase, the old and new readings, who corrected it, whether the new query is served, and each re-run answer with its asker and old and new figure. The correction's stored queries and `CORRECTS` are drawn in the memory graph. |
| "Corrected by" on a hit | The shelf: the stored query that served the answer replaced another. |
| "N queries, kept as steps" | The stored conclusion in the stage's `added` list, with its steps. |
| The drawer's "Memory (Relate)" section | The `step` (or `why`) event's `relate`: the statements Relate ran on the memory graph for that step (`trace.py`), their count and milliseconds, and up to two statements that search an index or follow a path, or else the largest read. |
| Rows on amber with the old figure struck through | `rows_changed` (`web.rows_changed`): the rows the same stored query gave the last time, compared by each row's first value, when the data was changed in between. |

Events can arrive milliseconds apart. The page queues them and gives each a minimum time on
screen (about a quarter of a second for a `doing`, a fifth of a second per lit label or
arrow, under a second for a memory stage), shorter when a backlog builds. A page opened on a
session that already ran draws it at once. Nothing is shown that did not run.

![A hit: the match and what it skipped](img/live-from-memory.jpg)

**The records behind a row.** A chevron on an answer row asks the server for the records
behind it (`graph/records.py`, `behind`), read from the store at that moment. The row's own
values are looked up as field values of the labels the query names. If exactly one node holds
one, the records shown are the nodes of the query's last other label (or the data set's
editable label) reached through the query's relationship types, narrowed to those holding a
value the query compares with ("status overdue"), with their count; a numeric field that adds
up to a figure in the row is shown as the total. If several nodes hold the value, the row is a
group (its count and first records). If none does, the row is shown as "A computed row." with
its columns. A click on a record id shows all its fields.

![An answer row opened to its records](img/live-popover.jpg)

**Changing a record.** On the company data each Invoice record has "Mark paid"; on retail,
"Cancel order" (not on a cancellation). The change is written to the session's working copy
(`tours.EDITS`). On NTSB and on your own store the data is read-only and there is no button.
The question on screen stays. After the change, the answer's foot says what changed and
shows an "Ask again" button; the edited record's button reads "paid" (or "cancelled") and is
disabled; the opened records are read again, keeping the query's filter. This works from any
answer row opened to its records. "Ask again" runs the same question as the same agent. If
the same stored query now gives other rows than it did before the change, the answer is
"Changed": a changed row keeps its place when it is on screen and is shown first when it is
further down, with the old figure struck through beside the new one; rows that are gone are
struck through.

![The same question after an invoice was paid](img/live-changed.jpg)

**The query drawer.** "Query" opens the Cypher that ran, its parameters, a Copy button,
the count of statements on the data (when statements ran on the data; not for "why"), and the
command that runs the same query on the session's data file. Under it, "Memory (Relate)": the
statement Relate ran on the memory graph for one step of the question, with its own Copy, the
statement count and milliseconds. The step shown is the first whose statements search an
index or follow a path, with a line that says which; when none does, the first step that ran
statements on the memory, which says "no index search or path in this step". The path in it is relative to the repository folder, so run it from
there:

```sh
uv run shuttle store query data/live/company.rl '<cypher>' --params '<json>'
```

`shuttle store query` refuses a statement that writes, opens the file read-only and prints
the columns and at most 200 rows. The session holds the data file read-only too (it reopens
it for writing only for the moment of a change), so the command works while the page runs.

The page is one HTML file with no build step (`src/shuttle/session/page.html`): vanilla
JavaScript and SVG, with its own layout code, and nothing loaded from the network. It names
Archivo and IBM Plex Mono first in its font stacks and falls back to system fonts. It is
served by `src/shuttle/session/web.py` from the standard library's HTTP server and runs the
same `Shell` as the terminal session. A Relate connection belongs to one thread and a Relate
file admits one connection, so one worker thread owns the store and the memory and does the
work, including the reads of the memory graph and of records; the HTTP threads only read a
log of events, which the page polls. The browser sends seven actions (next step, a step by
number, ask, why, correct, change the data, change one record) as JSON and never sends a
statement; it asks for records of a label or behind a row by name, and while a question
runs the page says "After this question." instead of reading them. One question runs at a time. A failed start (no
key, a rejected key, the memory file open elsewhere) is shown on the page as the same one
line the terminal prints, and a failure in the middle of a question appears with the
question and leaves the session running.

A correction in your own words starts from "Wrong reading?" on the last answer; it is sent as
the `correct` action, the same as `/correct TEXT` in the terminal session.

## What runs

- **The agent** is `claude-haiku-5-5` on the Anthropic API, in a plain tool loop
  (`src/shuttle/session/loop.py`, client in `src/shuttle/providers/agent.py`). Its tools are
  shuttle's own MCP tools (`ask`, `find`, `run`, `remember`, `note`, `recall`, `why`, `schema`),
  called in process on the same server object `shuttle mcp` serves. Its instructions are in
  `src/shuttle/session/prompts.py`, with today's date (the system clock when the session
  starts) sent after the prompt-cache marker, so that "current" or "this year" are read against it. The
  benchmark's prompts and the recorded `shuttle demo` carry no date.
- **The memory** is one Relate file, `data/live/<name>-memory.rl`. Its judgments (does a stored
  query fit this question, which value, do these rows answer the question) run on
  `google/gemini-decision-1` through OpenRouter's Decisions API.
- **The data** is a working copy, `data/live/company.rl`, built on first run from the dump in
  `data/`. The agent's queries are read-only; only `/change`, the data-change step and the page's
  record buttons write to it.
- **Each agent name is a separate conversation.** `/as NAME`, and every suggested step, starts
  from an empty context. A typed follow-up by the same agent carries its previous question and
  answer, and on the page any record changed since ("Mark paid"). What one agent learned reaches another only through the memory file.
- **The narration** (`src/shuttle/session/narrate.py`) is computed from the tool results: it
  prints the query, the first five rows, and what the memory did, and leaves out ids. The
  "answer" paragraph is the model's own text.
- **Relate statements** are counted by a wrapper around the memory's connection
  (`src/shuttle/graph/trace.py`); statements on the data are recorded by the same module. A step that searches an index or follows a path says so, and
  `/relate N` prints that statement.

## What is prepared and what is not

Nothing is recorded: every run calls both models. Three things are prepared so that the
suggested steps tell one story:

- The ten questions and commands of the suggested steps (`src/shuttle/session/tours.py`).
- Step 6. The agent in step 4 chooses a reading of "enterprise" by itself (it has picked each
  one in different runs). The session then says the other reading was
  meant, so that there is something to correct. The correction itself is the agent's work: it
  writes the new query, teaches it, and calls `recall` once.
- Step 9. `/change` with no argument runs one prepared write on the working copy: the customer
  with the largest overdue balance pays. `/change CYPHER` runs a statement of yours.

Three things in the session and the agent's instructions exist because the session went wrong
without them, and all are visible on screen:

- If the agent is about to finish without teaching the memory what it worked out, or after
  several queries without storing a conclusion, the session reminds it once and prints that it
  did. How often it happened is in the table below.
- If `find` flagged exactly one stored conclusion `CHANGED` earlier in the same question and
  the agent then stores a conclusion for that question without saying what it replaces, the
  session fills in the flagged one as `supersedes` and prints that it did
  (`session/loop.py`, `default_supersedes`). An explicit `supersedes` is kept, and nothing
  carries over to the next question or the next asker.
- When a word in the question has two readings in the data, the agent is told to take the
  likelier one, say which, and still teach it, instead of answering both ways and storing
  neither. Without that rule the agent did the latter in one of four runs of step 4, and
  steps 5 and 6 then had nothing to reuse or correct.

## Parts of one run

Step 1, the memory is empty:

```text
  memory.

[support-agent] Which customers have overdue invoices, and how much does each owe?
  [1]   1.7s  asked the memory for a stored query: not in memory
         the memory returned a brief to write one from: the part of the schema the question is
         about, 1 join route between its labels (shortest paths over the schema, which the
         memory holds as a graph)
           (:Invoice)<-[:HAS_INVOICE]-(:Subscription)<-[:HAS_SUBSCRIPTION]-(:Customer)
         (Relate: 43 statements on the memory graph, 73 ms; one of them does shortest path +
         variable-length path. /relate 1 shows it.)
  [2]   1.7s  asked the memory for a stored conclusion: none stored on this
  [3]   3.1s  wrote a query and ran it on the data: 26 rows
         MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]
         ->(i:Invoice {status: 'overdue'}) RETURN c.id AS customer_id, c.name AS customer,
         count(i) AS overdue_invoices, round(sum(i.amount)*100)/100 AS total_owed ORDER BY
         total_owed DESC
         customer_id  customer                overdue_invoices  total_owed
         CUS-00007    Lantern Freight Ridge   2                 10,698.80
         CUS-00008    Nettle Holdings Summit  1                 8,624.00
         CUS-00025    Umber Energy Harbor     1                 5,446.80
         CUS-00036    Brindle Systems         1                 4,216.00
         CUS-00016    Kelpie Pharma Apex      3                 3,326.40
         ... 26 rows in all
  [4]   5.4s  taught the query to the memory: kept: the next agent that asks this gets it from memory
         an independent check put p=0.91 on these rows answering the question

       answer
         Twenty-six customers have invoices marked overdue. Lantern Freight Ridge owes the most
         at 10698.8 across 2 invoices, followed by Nettle Holdings Summit at 8624.0 and Umber
         Energy Harbor at 5446.8. The amounts are the sum of each customer's overdue invoice
         amounts, sorted from highest to lowest.
         
         Source: queries I wrote now, which I have saved to memory.

   worked out now · 6.8 s · agent $0.0018 + memory judgments $0.0001
   the memory graph ran 111 Relate statements for this, 137 ms in all
```

Step 3, `/why`:

```text
why this answer: a path in the memory graph (no model call)
  question            "Who owes us money on overdue invoices?"
    -> answer         26 rows, from a stored query
    -> stored query   first written for "Which customers have overdue invoices, and how much
                      does each owe?" by support-agent
                      MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)
                      -[:HAS_INVOICE]->(i:Invoice {status: $p1}) RETURN c.id AS
                      customer_id, c.name AS customer, count(i) AS overdue_invoices,
                      round(sum(i.amount)*100)/100 AS total_owed ORDER BY total_owed DESC
    -> judged         to fit this question, by google/gemini-decision-1-20261111, p=0.97
    -> value          $p1 = overdue, chosen by google/gemini-decision-1-20261111, p=0.91
    -> evidence       taught, by support-agent: Which customers have overdue invoices, and how
                      much does each owe?
    -> evidence       verified, by result-check of a query taught by support-agent: p=0.91
                      that the result answers: Which customers have overdue invoices, and how
                      much does each owe?
    -> evidence       checked, by result-check
    -> reads          Customer.id, Customer.name, Invoice.amount, Invoice.status over
                      HAS_INVOICE, HAS_SUBSCRIPTION
  (Relate: 5 statements on the memory graph, 9 ms; one of them does variable-length path.
  /relate shows it.)
```

Step 6, one correction:

```text
step 6 of 10: A person says the other reading was meant (the session takes whichever reading the
  agent did not store). One correction: the stored query is replaced, and every answer that used
  it is listed and run again. No answer is deleted.

the stored query for "What is the overdue balance of the enterprise accounts?" is said to be
  wrong: enterprise means the customer segment (Customer.segment = 'Enterprise'), not the plan
  tier

[you] Correct the stored query: enterprise means the customer segment (Customer.segment = 'Enterprise'), not the plan tier
  [1]   2.4s  wrote a query and ran it on the data: 1 row
         MATCH (c:Customer {segment: $segment})-[:HAS_SUBSCRIPTION]->(:Subscription)
         -[:HAS_INVOICE]->(i:Invoice {status: $status}) RETURN count(i) AS overdue_invoices,
         round(sum(i.amount)*100)/100 AS overdue_balance
         with $segment = Enterprise, $status = overdue
         overdue_invoices  overdue_balance
         1                 8,624.00
  [2]   3.8s  taught the query to the memory: kept: the next agent that asks this gets it from memory
         an independent check put p=0.86 on these rows answering the question
  [3]   5.8s  corrected the stored query once, for every agent: 2 answers marked, 2 recomputed, none deleted
         finance-agent asked "What is the overdue balance of the enterprise accounts?"
           run again on the corrected query with Customer.segment = Enterprise, Invoice.status =
           overdue: 1 row then, 1 row now
         ops-agent asked "How much overdue money do enterprise accounts owe us?"
           run again on the corrected query with Customer.segment = Enterprise, Invoice.status =
           overdue: 1 row then, 1 row now

       answer
         The stored query filtered customers on plan_tier = 'enterprise'; the corrected version
         filters on Customer.segment = 'Enterprise' and keeps the overdue status filter. The
         corrected query returns 1 overdue invoice totalling 8624.0. Two earlier answers were
         marked as corrected and recomputed, both still returning one row.
         
         This answer comes from a query I wrote now and stored as a corrected template, which is
         now served, with the original query corrected to point to it.

   worked out now · 7.3 s · agent $0.0013 + memory judgments $0.0000
   the memory graph ran 131 Relate statements for this, 108 ms in all
```

Steps 9 and 10, the data changes under a stored conclusion:

```text
step 9 of 10: The data changes under the memory: the largest debtor pays. The memory is not
  told.
change to the data (data/live/company.rl): the customer with the largest overdue balance pays all of its overdue invoices
  Lantern Freight Ridge paid its 2 overdue invoices (10,698.80); they are now marked paid in the data
  The memory was not told. Ask again and see what it does with what it stored.

step 10 of 10: The stored conclusion is flagged as changed instead of being repeated; the agent
  runs its steps again and stores the new one.
[support-agent] Where is the overdue money concentrated?
  [1]   2.0s  asked the memory for a stored query: not in memory
         ...
  [2]   2.0s  asked the memory for a stored conclusion: found 1
         "Overdue invoices: split by segment and billing cycle, and largest overdue customer", written by finance-agent
         ...
         CHANGED: the data is not what it was when this was written (3 of 3 queries it rests on
         return other rows now)
         ...
         agent: The stored finding's data has changed since it was written, so I'll re-run its
         queries.
  [3] to [5]: the three queries again, on the data as it is now
         ...
  [6]  10.0s  stored its conclusion with the steps behind it: kept: "Overdue money concentration, refreshed"
         Re-run of the overdue-invoice queries: 30 overdue invoices totalling 48334.06 across 25
         customers. By segment and billing cycle, SMB monthly holds 29994.96 (18 invoices),
         Mid-Market monthly 6886.80 (2), Enterprise monthly 8624.00 (1), Startup monthly 2828.30
         (9). Most of the money is SMB monthly, about 62 percent. The largest single overdue
         balance is Nettle Holdings Summit (CUS-00008, Enterprise) at 8624.00, followed by Umber
         Energy Harbor (CUS-00025, Mid-Market) at 5446.80 and Brindle Systems (CUS-00036, SMB)
         at 4216.00. The earlier finding's figures (59032.86 across 32 invoices, Lantern Freight
         Ridge as largest) no longer match the data.
         it rests on 3 answers; 3 steps kept; it replaces the earlier conclusion
       answer
         The overdue money is concentrated in SMB monthly subscriptions: 29994.96 of the
         48334.06 total across 30 invoices and 25 customers. The largest single balance is
         Nettle Holdings Summit (CUS-00008, Enterprise) at 8624.00, followed by Umber Energy
         Harbor at 5446.80 and Brindle Systems at 4216.00. A stored finding by finance-agent
         gave different figures, so I re-ran its queries and the figures above are from the new
         rows; I've noted the refreshed conclusion.
         
         Source: queries I ran now, which supersede the stored finding by finance-agent.
   worked out now · 11.8 s · agent $0.0029 + memory judgments $0.0002
   the memory graph ran 182 Relate statements for this, 156 ms in all
8 questions: $0.0140 (agent $0.0125 on claude-haiku-5-5, memory judgments $0.0015); the session stops at $1.00
The memory is in data/live/company-memory.rl. /mcp in a session prints how to use it from Claude Code.
```

## How it was checked

With real keys, on 2026-12-09. A run counts as done when every step did what the README's table
says: steps 2 and 5 answered from memory, step 6 marked and recomputed 2 answers, step 7 stored
a conclusion, step 8 answered from it, step 10 showed it as `CHANGED` and replaced it.

Three runs from fresh clones of `main` (`git clone`, `uv sync`, keys in `.env`,
`uv run shuttle try`):

| Run | What was typed | Result | Time | Cost |
| --- | --- | --- | --- | --- |
| 1 | Enter ten times, `/memory`, `/cost` | Done. No reminder. | 62 s | $0.0132 |
| 2 | The ten steps with `and which of them are in EMEA?` typed after step 2 and `/relate 3` after step 6; then four typed questions as two other agents | Done. In step 7 the agent first stored two single queries and was reminded once to store the conclusion, which it then did. The follow-up and the four typed questions worked; both rewordings by the second agent came from memory (2.8 s and 2.9 s against 6.9 s). | 90 s | $0.0191 (13 questions) |
| 3 | Enter ten times; then `shuttle mcp` over stdio with an MCP client on the files the session built; then `shuttle try --data ntsb`, Enter five times | Done, no reminder. The MCP server listed 21 tools, `ask` returned the stored answer and `find` the stored conclusion. NTSB: all five steps, step 2 from memory, the conclusion found in step 5. | 66 s; NTSB 55 s | $0.0127; NTSB $0.0086 |

Across these three runs a question answered from memory took 2.8 to 5.0 s and one worked out
with a single query 6.6 to 8.8 s; a question answered from a stored conclusion took 3.7 to
5.3 s and the investigation behind it 12.7 to 15.3 s. These timings predate the judge in
`find` (up to two decision calls when its words do not settle whether a stored conclusion is
about the question); they were not measured again.

Before that, during development, the ten steps were run 11 times. Two runs left the described
path, and both causes were then changed:

- Step 4, once: the agent ran both readings of "enterprise", answered both ways and stored
  neither, so step 5 was worked out again and step 6 corrected one answer, not two. The
  agent's instructions now say to take the likelier reading and teach it. Steps 1 to 6 were
  then run 6 more times, all as described.
- Step 7, once: the agent stored its single queries and no conclusion, so steps 8 and 10 had no
  conclusion to find. The session now reminds the agent once in that case. That reminder fired
  in 4 of the 9 full runs made since (3 of them under an earlier wording of the step-4 rule).

Also checked by hand: no key (one line naming the variable, exit code 2, nothing written), a
rejected Anthropic key and a rejected OpenRouter key (one line each, before the first
question), the memory file open in another `shuttle try` (one line saying to stop the other
process). A key that is out of credit or over its limit could not be produced on demand; that
path is covered by `tests/test_session.py` and by the 402 and 403 handling in
`providers/openrouter.py`.

No test calls a model or the network: `tests/test_session.py` drives the same loop, toolbox,
narration and commands with a scripted agent and a scripted decision provider.

### Retail (`--data retail`)

On 2026-12-10, with real keys, from the development tree. Correct means each answer's figures
match a Cypher query run by hand on the same store, under the reading the agent stated.

| Run | What was run | Result | Cost |
| --- | --- | --- | --- |
| 1, 2 | The eleven steps, `--tour`, terminal | Every answer correct. Steps 2 and 5 from memory, step 9 from the stored conclusion, step 11 flagged it "CHANGED" and replaced it. Step 7 was worked out again, not served from memory, in both (run 1 asked "Which products bring in the most money?"; run 2 "...the most revenue?", before the second fix below). | $0.0132, $0.0124 |
| 3 to 6 | The same after both fixes; runs 5 and 6 also with today's date in the prompt | Every answer correct, every step on the described path. Step 7 from memory in 3.4 to 5.0 s against 7.7 to 9.5 s. | $0.0108 to $0.0116 |
| 7 to 9 | The eleven steps on the page (headless Chrome, 1440 by 900), then the example questions | Every step on the described path, answers correct. In runs 7 and 8 two of the examples then offered ended unverified; they were replaced by the three now offered, which were run on the page and stored as verified, and run again in run 9. | $0.0118, $0.0105, $0.0119 for the steps |

Step 7 was the weak step. The judge declined the corrected stored query for reworded
questions because its description read `where Invoice.Invoice STARTS WITH $p2` for a query
that keeps the invoices that do not start with "C". Descriptions now say `not` (first fix), and
give the value of a fixed parameter, `STARTS WITH "C"` (second fix). Since the second fix, "Which
products bring in the most revenue?" came from memory in all 10 runs that reached it (3 of 4
with the first fix alone). After the date change the company tour (on path, $0.0130) and the
NTSB tour (on path, $0.0076) were run once each as well.

### Tour wording (2026-12-10)

Terminal runs from an empty memory (`--fresh`, Enter for every step), causes read from the
memory file (`shuttle store query`):

- **NTSB step 2 was worked out again in 2 of 7 runs** (3 of 6 in an earlier check). Step 1
  was "How many accidents in 2022 were fatal?". The data holds one fatal *incident*
  (`ev_type = 'INC'`) beside 328 fatal accidents, and in the failing runs the agent grouped by
  `ev_type` instead of filtering it (rows `ACC 328`, `INC 1`). The result check put p=0.34 on
  two rows answering a "how many" question, so the query was kept unverified and step 2 had
  nothing to be served from. Step 1 now reads "How many accidents in 2022 were fatal? Count
  accidents only, not incidents." In 11 runs since, the agent filtered `ev_type = 'ACC'`, the
  check passed (p=0.92 to 0.95) and step 2 came from memory, 328 each time.
- **Retail step 9 was worked out again in 1 of 6 runs**: the step 8 agent was unsure whether
  an invoice number starting with C means cancelled, and stored no conclusion (the agent's
  instructions keep a guess out of what it stores). Step 8 now says so, as the data source
  documents it: "(a cancelled invoice's number starts with C)". With that alone step 9 came
  from the stored conclusion in 8 of 8 runs, but step 8 needed fewer queries and in 4 of 8
  runs the step 11 agent re-ran one query and stored it as a single query, not a new
  conclusion. Steps 9 and 11 now ask "Which big customers cancel most, and what do they
  cancel?", which needs two of the conclusion's queries again. In 8 runs since, every step was
  on the described path: step 9 from the stored conclusion, step 11 flagged it `CHANGED` and
  stored a new conclusion, in 6 of 8 marked as superseding the old one (in 2 the agent stored
  it without `supersedes`). The session now fills in `supersedes` in that case (see above).
  On 2026-12-10, after that change, 4 retail and 2 company tours (`--tour --fresh`, $0.0117 to
  $0.0143 each): in all 6 the memory held 2 conclusions afterwards, the old one replaced
  (checked with `shuttle store query` on the memory file). In all 6 the agent passed
  `supersedes` itself, so the session's fill-in was not needed in these runs; it is covered by
  the tests in `tests/test_session.py`.

The company tour, which shares nothing changed here, was run twice (on path), and the three
example questions of each data set were asked after a tour and stored verified.

### Readings for one asker (`--tour readings`)

On 2026-12-10, with real keys (`claude-haiku-5-5`, `google/gemini-decision-1`), from the
development tree, each run from an empty memory:

```sh
uv run shuttle try --data company --fresh --tour readings --memory /tmp/m1.rl
printf '/as ops-agent\nHow much do enterprise accounts have overdue?\nWhat is the total overdue amount for enterprise customers?\nOverdue balance, enterprise accounts?\n/as finance-agent\nHow much do enterprise accounts have overdue?\n/quit\n' \
  | uv run shuttle try --data company --memory /tmp/m1.rl
```

| Run | Result | Cost |
| --- | --- | --- |
| 1 to 3 | The five steps. finance-agent picked the segment reading every time (8,624.00); ops-agent's `--for me` reading was the plan tier (11,950.40), with its one earlier answer recomputed. Step 4: ops-agent, from memory, "your reading: plan tier"; step 5: finance-agent, the same words, from memory, "everyone's reading: segment; 1 other (ops-agent) reads it as plan tier". | $0.0051, $0.0052, $0.0045 |
| 2, 3, reworded | Three rewordings by ops-agent and one by finance-agent on each memory: all 8 from memory with the right reading (6 of 6 for ops-agent's reading). | $0.0027, $0.0027 |
| company tour | The ten company steps once after the change: on the described path; step 6 corrected for everyone as before, both answers recomputed; step 10 flagged the conclusion as changed. | $0.0133 |

Both figures match `uv run shuttle store query` on a fresh copy of the company data:
`MATCH (c:Customer)--(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'}) WHERE
c.segment='Enterprise' RETURN sum(i.amount)` gives 8624.0, and with `c.plan_tier='enterprise'`
11950.4. A rewording reaches the asker's reading only when the matcher first finds the stored
query everyone gets; a wording it misses is worked out again as before.

### The page

The page was driven in Chrome on 2026-12-09 with real keys. First, from a fresh clone of
`main` (`git clone`, `uv sync`, `uv run shuttle try --web`):

| Run | What was clicked | Result | Cost |
| --- | --- | --- | --- |
| 1 | The ten steps | Done. Steps 2 and 5 from memory (4.4 s and 3.2 s against 7.2 s and 9.6 s); step 8 from the stored conclusion (7.2 s against 19.2 s). In step 7 the agent was reminded once to store its conclusion. | $0.0140 |
| 2 | `--fresh`, same clone. Steps 1 and 2; `and which of them are in EMEA?` typed as finance-agent; steps 3 to 10; the button `How many customers are on each plan tier?`; the same in other words, typed, as `another-agent`; "Why this answer" | Done. The follow-up was worked out and stored. Step 5 from memory (3.5 s against 7.2 s), step 8 from the conclusion (4.3 s against 16.0 s), one reminder in step 7. The typed rewording came from memory (3.1 s against 7.1 s), and its path showed the judgment that matched it. | $0.0168 (11 questions) |
| 3 | `--data ntsb`: the five steps | Done. Step 2 from memory (4.2 s against 6.9 s); step 5 from the stored conclusion (4.0 s; the investigation took 17.3 s, with one reminder). | $0.0069 |

The reminder in the investigation step fired in all three of these runs. It is shown on the
page when it happens.

Before that, during development:

| Run | What was clicked | Result | Cost |
| --- | --- | --- | --- |
| 1 | The ten steps; then the button `How many customers are on each plan tier?`; then the same in other words, typed, as `another-agent` | Done. The typed rewording came from memory (3.7 s against 6.5 s). | not recorded |
| 2 | The ten steps, from a fresh memory | Done. Steps 2 and 5 from memory (3.8 s and 4.7 s against 7.3 s and 6.9 s); step 8 from the stored conclusion (4.3 s against 13.4 s). | $0.0124 |
| 3 | Step 1; "Ask the same as finance-agent"; "Why this answer"; the other nine steps; `Which services had the most incidents?` typed as `ops-agent`; then a correction typed into the box under that answer | Done. The correction (`count only incidents of the highest severity`) replaced the stored query and recomputed the one answer that used it; the check of the new rows against the original question did not pass (p=0.09), so the page shows the new query as "unverified, not served". | $0.0164 (11 questions) |
| 4 | `--data ntsb`: the five steps | Done. Step 2 from memory (3.8 s against 7.0 s); step 5 from the stored conclusion (4.9 s; the investigation took 26.2 s). | $0.0088 |

After the page was redesigned to follow DESIGN.md (2026-12-09), it was driven in Chrome again
with real keys, from the development tree:

| Run | What was clicked | Result | Cost |
| --- | --- | --- | --- |
| 1 | Light theme: the ten steps, "Relate statements" unfolded after step 2 | Done. Steps 2 and 5 from memory (4.0 s and 3.9 s against 6.6 s and 8.0 s); step 8 from the stored conclusion (5.3 s against 13.1 s). | $0.0123 |
| 2 | Dark theme (the button), the ten steps | Done, one reminder in step 7. Steps 2 and 5 from memory (4.5 s and 3.4 s against 7.2 s and 7.3 s). Step 8 came from the stored conclusion but took 21.6 s, longer than the 20.0 s the investigation took. | $0.0132 |
| 3 | `--data ntsb`: the five steps, then a typed rewording as `another-agent`, then the correction box opened | Done. Step 2 and the typed rewording from memory (4.3 s and 4.0 s against 7.5 s); step 5 from the stored conclusion (4.7 s against 22.1 s). | $0.0085 |

The failed starts (no key, a rejected key, the memory file open elsewhere) were looked at
again in both themes, and the page at 1280 wide.

Failed starts were checked on the page as well: no key, a rejected key, and the memory file
open in another `shuttle try`. Each shows one line and nothing else (no key was checked again
from the fresh clone). A port already in use is
one line in the terminal before anything else is done.

Three things were found and changed in these runs. The buttons were rebuilt on every poll, so
a click could land on a button that had just been replaced and do nothing; they are now
rebuilt only when the state changes. The correction was asked for in a browser dialog; it
became a box under the answer (the present page runs the suggested correction only). The path
behind an answer was drawn twice, in the answer and in the side panel; it was then drawn once.

The page was rebuilt as two graphs on 2026-12-10 and driven again with real keys, from the
development tree, in headless Chrome at 1440 by 900 (screenshots after every step) and
watched in a Chrome window at 1280 wide. The screenshots were then read cold by a reviewer
that had not seen the page; legends, the line from a question to the conclusion it was
answered from, and the state after the last step were changed after that review:

| Run | What was clicked | Result | Cost |
| --- | --- | --- | --- |
| 1 to 8 | The ten steps, eight times, the last on the final page | Done each time. Steps 2 and 5 from memory, step 8 from the stored conclusion. In the last run: 5.6 s and 2.7 s against 7.1 s and 6.7 s; 3.4 s against 10.1 s. The "Changed" mark in step 10 was missing in the first two runs (the page read the wrong key) and shown from the third. | $0.0117 to $0.0129 each |
| 6 | The four example questions then offered, as support-agent | Three were worked out and stored. `How many tickets are open, by priority?` ended unverified and was taken off the page. | $0.0050 |
| 7 | `--data ntsb`: the five steps | Done. Step 2 from memory (3.2 s against 5.1 s); step 5 from the stored conclusion (3.7 s against 13.9 s). | $0.0072 |
| 8 | `--data ntsb` at 1280 wide: three example questions | Two were worked out and stored. `How many accidents happened in instrument weather?` ended unverified and was replaced. | $0.0044 |
| 9 | `--data ntsb` on the final page: the five steps, then the example `Which aircraft makes appear most often?` | Step 1's query did not pass its check (stored as unverified), so step 2 was worked out again, not served from memory; the page showed the stored query dashed, "unverified". Step 5 came from the stored conclusion (4.1 s against 17.7 s). The example was worked out and stored. | $0.0105 |
| 10 | `--data ntsb` once more: the same | Step 2 from memory (4.4 s against 5.2 s); step 5 from the stored conclusion (3.4 s against 18.3 s). The example was worked out and stored. | $0.0091 |
| 11 | Step 1; ops-agent asks the same in other words and is told to keep a conclusion resting on that answer; then a correction of that stored query in other words (`count only invoices more than 30 days overdue`), sent as the page's `correct` action | Done. The correction lists the stored conclusion that rests on the query, with its check. Before the fix in `narrate._recall` this ended the question with "the session failed". | $0.0050 |

The tables above were made on earlier versions of the page: the two-graph page and, before
it, the page with step cards and a statements drawer. The page was then redesigned to its
present form (one data graph, the current question, one memory line, the records behind a
row, the record buttons and the query drawer). Runs on the present page are not in these
tables.

On 2026-12-10 the session prompt gained one rule: every figure in the written answer must be
a value a row shows, and a total or a count needs a query that returns it (the agent had
written 58,032.86 for an overdue total the rows put at 59,032.86). The page also marks a
large or decimal figure in the written answer that no row holds ("1 figure not in the rows"),
allowing for the rows' rounding; it does not check figures when the rows were cut short. The
tours were run again on that page with real keys, in headless Chrome:

| Run | What was clicked | Result | Cost |
| --- | --- | --- | --- |
| 1 | The ten company steps, from empty memory, 1440 by 900 | Every step on the described path. Step 7's total was 59,032.86 across 32 invoices (checked with `shuttle store query`). Step 8 from the stored conclusion (search, judge p 0.89, fresh, serve). Step 10 flagged the conclusion, 3 of 3 queries changed. | $0.0144 |
| 2 | The ten company steps again; before step 3, a row opened and "Mark paid", then "Ask again"; after step 10, fifteen typed questions from "More to try" as three agents (24 questions in all) | Every tour step on the described path. Fourteen stored queries and two conclusions at the end. | $0.0342 |
| 3 | `--data retail`, the eleven steps, 1280 by 800 | Every step on the described path. The step 6 correction reads "ranked by units sold" then "ranked by revenue"; both earlier answers re-run (top: RABBIT NIGHT LIGHT, 47,513.37, checked). | $0.0114 |
| 4 | `--tour readings`, the five steps, from empty memory | On path. ops-agent's own reading: 8,624.00 then 11,950.40 (4 invoices), checked. | $0.0047 |
| 5 | `--data ntsb`, the five steps | On path. Step 2 from memory (2.8 s against 5.3 s); step 5 from the stored conclusion (3.9 s against 23.2 s). | $0.0098 |

Across these runs an answer from memory took 2.0 to 4.8 s and one worked out with a single
query 4.2 to 9.1 s. A later check the same day saw answers from memory take up to 5.7 s.

## Where it falls short

- **The data graph shows what a statement names, not which records it read.** The labels and
  relationship types are read from the statement's text. A query that names a label and
  matches no record lights it all the same.
- **Skipped counts exist only for items taught in the same session.** The figures of the
  question that taught a stored item are kept in the session, not in the memory file. With
  `--keep`, a hit on an item from an earlier session shows the match without the skipped
  chips.
- **The records behind a row are found by value lookup.** The row's values are matched to
  field values of the labels the query names; the query itself is not run backwards. A value
  that occurs on several nodes makes the row a group. At most 200 records are read behind
  one row, before they are narrowed. The count says "200+" only when 200 are left after
  narrowing; a narrowed count out of a capped read can be short without saying so.
- **A row of computed figures has no records.** When none of its values is a field value
  (a count by segment, a total), the page says "A computed row." and shows the columns.
- **Reuse of a stored conclusion is counted per session only.** A `find` that returns a
  conclusion leaves no relationship in the memory graph, so "reused" for a conclusion counts
  the agents answered from it in this session. Reuse of a stored query is in the graph.
- **"Changed" compares with the same stored query's last rows in this session.** An answer
  worked out again after a change, or a stored query first used in an earlier session, has
  nothing to compare with and gets its usual verdict.
- **A typed correction that changes what the question means ends up unverified.** The check
  compares the corrected query's rows with the original question. In run 3 of the page the
  correction narrowed "most incidents" to the highest severity; the check put p=0.09 on it,
  and the memory kept the corrected query but will not serve it. The prepared correction in
  step 6 picks between two readings of the same question and passed in every run.

- **A reworded question is not always answered from memory.** The decision model has to judge
  that the stored query fits. It declined "Number of fatal accidents?" for a stored "How many
  accidents in 2022 were fatal?" (no year in the second), and the agent wrote the query again.
  Measured on a benchmark, 28 to 43% of reworded questions came from memory
  ([measurements.md](measurements.md)). The rewordings in the suggested steps matched in
  every run made.
- **The speed difference is real and modest.** The ranges are in the section above. Most of
  what remains when an answer comes from memory is the agent's two model turns.
- **A stored query does not survive a change in its rows.** shuttle compares a stored query's
  result with its own previous result. After step 9, the query from step 1 returns 25 rows
  where it returned 26. Asked again, it is answered once with trust low (the session says
  why), and the memory stops serving that query until an agent teaches it again. A stored
  conclusion handles the same event better: it is flagged and replaced. The rule was written
  for data that holds still; on data that changes every day it would retire stored queries
  about as fast as they are reused.
- **It is not cheaper or more accurate on single questions.** See the README's Results. The
  session shows what a shared memory adds: reuse across agents, a path to why, one correction,
  a check before a conclusion is repeated.
- **The memory serves the reading it was taught.** Step 5 shows an agent being served a
  reading a person then calls wrong. Nothing flags it before the person does.
- **The answer paragraph is the model's.** It sometimes writes 8624.0 for 8,624.00. The rows
  above it are printed by the session from the query result.
- **The correction replaces one reading with another.** It is not ground truth.
- **Changing the data is a demonstration on a synthetic working copy.** On your own store the session
  opens the data read-only; a stored conclusion is still checked against it on every `find`.
