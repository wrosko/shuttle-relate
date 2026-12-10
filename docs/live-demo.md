# The live session: `shuttle try`

`uv run shuttle try` is the demo: a session in the terminal where a real agent answers
questions through shuttle's tools and every step is printed. This page says how it is built,
shows parts of one run, and records how it was checked and where it falls short. The commands
and what you need are in the [README](../README.md#run-it).

## What runs

- **The agent** is `claude-haiku-5-5` on the Anthropic API, in a plain tool loop
  (`src/shuttle/session/loop.py`, client in `src/shuttle/providers/agent.py`). Its tools are
  shuttle's own MCP tools (`ask`, `find`, `run`, `remember`, `note`, `recall`, `why`, `schema`),
  called in process on the same server object `shuttle mcp` serves. Its instructions are in
  `src/shuttle/session/prompts.py`.
- **The memory** is one Relate file, `data/live/<name>-memory.rl`. Its judgments (does a stored
  query fit this question, which value, do these rows answer the question) run on
  `google/gemini-decision-1` through OpenRouter's Decisions API.
- **The data** is a working copy, `data/live/company.rl`, built on first run from the dump in
  `data/`. The agent's queries are read-only; only `/change` writes to it.
- **Each agent name is a separate conversation.** `/as NAME`, and every suggested step, starts
  from an empty context. A typed follow-up by the same agent carries its previous question and
  answer. What one agent learned reaches another only through the memory file.
- **The narration** (`src/shuttle/session/narrate.py`) is computed from the tool results: it
  prints the query, the first five rows, and what the memory did, and leaves out ids. The
  "answer" paragraph is the model's own text.
- **Relate statements** are counted by a wrapper around the memory's connection
  (`src/shuttle/graph/trace.py`). A step that searches an index or follows a path says so, and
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

Two things in the agent's instructions exist because the session went wrong without them, and
both are visible on screen:

- If the agent is about to finish without teaching the memory what it worked out, or after
  several queries without storing a conclusion, the session reminds it once and prints that it
  did. How often it happened is in the table below.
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

   6.8 s · worked out now · agent $0.0018 + memory judgments $0.0001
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

   7.3 s · worked out now · agent $0.0013 + memory judgments $0.0000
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
   11.8 s · worked out now · agent $0.0029 + memory judgments $0.0002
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
5.3 s and the investigation behind it 12.7 to 15.3 s.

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

## Where it falls short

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
- **`/change` is a demonstration on a synthetic working copy.** On your own store the session
  opens the data read-only; a stored conclusion is still checked against it on every `find`.
