# shuttle

shuttle is a memory for AI agents that query a company's data. When one agent works out the
query that answers a question, shuttle keeps it; the next agent that asks the same thing in
other words gets the answer from memory. Conclusions that took several queries are kept with
the steps behind them, a wrong stored query is corrected once for every agent that used it,
and a stored conclusion is checked against the data before it is repeated. The memory is one
[Relate](https://relatedb.ai) graph in a single file. An entry for the Relate by Neo4j
Hackathon.

## Run it

You need [`uv`](https://docs.astral.sh/uv/) and two API keys: an Anthropic key (the agent,
`claude-haiku-5-5`) and an OpenRouter key (the memory's judgments, `google/gemini-decision-1`).

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync                                  # installs Relate and the rest
cp .env.example .env                     # put the two keys in it
uv run shuttle try --web                 # opens http://127.0.0.1:8766/
```

`shuttle try --web` serves one page on your machine and opens it. The page shows three
things: the company's data on the left, the current question with its answer on the right,
and one line about the memory under it. The black band on top has the next suggested
question and "Run". Run it and a real agent answers through shuttle's tools. Nothing is
recorded or scripted: the models are called each time, so wording and timings differ from
run to run.

The data is drawn as its schema: one circle per kind of thing, sized by how many there are,
and one arrow per kind of relationship. When a statement runs on the data, the labels and
relationships it names light up, numbered in the order it names them. On a miss, a rail
lights Memory, Data, Answer as each happens, the seconds tick, and the rows land. The query
the agent taught drops into the memory line as a mark.

![A first question: memory miss, the query the agent wrote lit on the data, 26 rows, and the first mark in the memory line](docs/img/live-worked-out.jpg)

When another agent asks the same thing in other words, the page shows the match: the new
question, "same as", the stored question, who taught it and how often it was reused. Under it,
struck through, is what this answer did not have to do, counted against the question that
taught it: lookups, queries written, checks, model turns, statements on the data.

![A hit: the new question matched to the stored one, with the skipped work struck through](docs/img/live-from-memory.jpg)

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

![After an invoice was marked paid: the same question again, "Changed"](docs/img/live-changed.jpg)

![An answer row opened to the invoice records behind it, each with "Mark paid"](docs/img/live-popover.jpg)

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
colour means, the wording) are in [DESIGN.md](DESIGN.md), which follows the
[DESIGN.md format](https://github.com/google-labs-code/design.md).

`uv run shuttle try` (without `--web`) is the same session in the terminal: Enter runs the
next step, and there are commands for the rest (`/why`, `/correct`, `/change`, `/memory`).
A correction in your own words (`/correct TEXT`) is in the terminal session only; the page
runs the suggested one.

The ten suggested steps follow one subject, overdue invoices, through everything shuttle
does:

| Step | What happens | What to look for |
| --- | --- | --- |
| 1 | support-agent asks which customers have overdue invoices | The memory is empty. The agent writes a query, runs it, and teaches it to the memory. |
| 2 | finance-agent asks the same in other words | Answered from memory: no query written, and faster. |
| 3 | Why this answer | The path from that answer to the stored query, who wrote it, what checked it, the fields it reads. |
| 4, 5 | Two agents ask about "enterprise accounts" | "Enterprise" is a customer segment and also a plan tier in this data. The first agent picks a reading; the second is served it. |
| 6 | A correction | A person says the other reading was meant. The stored query is replaced once; both earlier answers are listed and run again. |
| 7 | finance-agent investigates what the overdue invoices have in common | Several queries. The conclusion is kept with its steps. |
| 8 | ops-agent asks where the overdue money is concentrated | It gets that conclusion, with its steps, after shuttle has run them again to check. |
| 9 | The data changes | The largest debtor pays, in the session's working copy of the data. The memory is not told. |
| 10 | support-agent asks the question from step 8 | The stored conclusion is flagged as changed, not repeated. The agent runs its steps again and stores the new one. |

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

A longer transcript, and how the session was checked: [docs/live-demo.md](docs/live-demo.md).

**Your own questions.** Type anything about the data under "Ask your own" (or at the terminal
prompt), and pick who asks. Three that work on the demo company are offered under the box: `Which services had the most
incidents?`, `How many customers are on each plan tier?` and `Which team owns the most
services?`. After step 1 or 2, the follow-up
`and which of them are in EMEA?` continues the same agent's conversation. Then pick another
agent (`/as another-agent` in the terminal) and ask one of them again in your own words
(`How many customers do we have per plan tier?` came from memory when we tried it). Not every
question ends in a stored query: when the check of the rows does not pass, the session says
the query was kept as an unverified example and will not be served.

| In the terminal session | Does |
| --- | --- |
| Enter | on an empty line: the next suggested step (`/tour` lists them); a line of only spaces does nothing |
| `/as NAME` | ask as another agent: a new conversation that shares only the memory |
| `/why` | the path from the last answer to its stored query, its checks and its fields |
| `/relate [N]` | the Relate statements the memory ran for step N of the last answer, to read or paste into a Relate shell |
| `/memory` | what the memory holds now: stored queries, who used them, stored conclusions |
| `/correct TEXT` | say what is wrong with the stored query behind the last answer |
| `/change [CYPHER]` | change the working copy of the data (no argument: the largest debtor pays) |
| `/cost`, `/mcp`, `/quit` | spend so far; how to use this memory from Claude Code; end |

**Cost.** All ten steps cost $0.012 to $0.014 in every full run made, in the terminal and on
the page (59 to 66 seconds of waiting);
one question is $0.001 to $0.004. The session stops at $1.00 (`--budget`): once it has spent
that, no model turn or tool call starts, so only the one call running when the budget is
reached can pass it, by what that call costs. The agent pays for
its own tokens on the Anthropic key; each judgment by the memory costs about $0.0001 on the
OpenRouter key.

**When something is wrong** you get one line that says what to do, in the terminal and on the
page: a key that is missing or
rejected (checked before the first question, at no cost), a key that is out of credit or over
its limit (at the first call that needs it), or a file that is open in another process (a Relate file admits one connection, so stop `shuttle ui` or an MCP
server that uses the same file), or a port that is taken (`--port`). `uv run shuttle doctor` says which keys are set, never their
values. `uv run shuttle try --dry-run` prints what would be used and calls nothing.

**Other data.** `uv run shuttle try --web --data ntsb` runs the same session on real public data:
one year (2022) of the US NTSB aviation accident database, as published, with its coded
column names (`ev_highest_injury`, `far_part`). It has five suggested steps and no
correction or data-change step. `--data retail` is three months of a real UK gift
wholesaler's invoices (UCI Online Retail II, cancellations kept as published), with all five
kinds of step: "best-selling" read as units, then corrected to revenue; a conclusion about
which big customers cancel most, flagged after a cancellation is recorded.
`uv run shuttle try --web --store yours.rl --memory memory.rl` runs it
on your own Relate store, opened read-only; only `memory.rl` is written. The page starts
from an empty memory every time (the last one is moved to `<name>.previous.rl`); `--keep`
goes on with the memory and the data copy of the last session, and the page then says
"kept from earlier". In the terminal session the memory is kept unless you pass `--fresh`.

The demo company is synthetic ([data/README.md](data/README.md)): it is small enough to read,
has business questions anyone recognises, has one built-in ambiguity ("Enterprise"), and its
working copy can be changed without falsifying anything real.

## From Claude Code or another MCP client

`shuttle try` runs its own agent so that nothing has to be wired up. The same tools are an MCP
server. After a session, stop it (Ctrl-C) and give Claude Code the memory it built:

```sh
claude mcp add shuttle -- uv run --directory "$PWD" shuttle mcp \
  --store "$PWD/data/live/company.rl" --ledger "$PWD/data/live/company-memory.rl"
```

Then, in Claude Code: `Use shuttle: where is the overdue money concentrated?` (the stored
conclusion, checked against the data), `Use shuttle to answer: how many customers are on each
plan tier?` (not in memory: the agent gets a brief, writes the query, and teaches it with
`remember`), then the same in other words in a new conversation (from memory), and `Ask
shuttle why it gave that answer`. The server itself needs
only `OPENROUTER_API_KEY`. Tools, results and other clients: [docs/mcp.md](docs/mcp.md).

## Without keys: a recording

```sh
uv sync && uv run shuttle demo setup     # builds the data and a recorded memory
uv run shuttle demo run                  # a recorded session, replayed in the terminal
uv run shuttle ui --demo                 # the same recording as pages: http://127.0.0.1:8765/
```

This replays what three agents left behind after 225 asks (66 stored queries, recorded, not
edited): one mistake found and corrected across 5 answers, and a field rename caught. It calls
no model and takes no questions; it is there for when you have no key. `shuttle ui --demo
--live` adds an ask box to the page. How the recording was made:
[docs/demo-memory.md](docs/demo-memory.md). The page can also show the memory a live session
built: `uv run shuttle ui --store data/live/company.rl --ledger data/live/company-memory.rl`
(after quitting the session).

![The explorer's first screen on the recorded memory](docs/landing.png)

## Why a graph

One agent read "Enterprise" as a plan tier, and the memory served that query to others. Which
answers were wrong, and who got them? In the memory graph that is one statement (abridged
from `RECALL` in `src/shuttle/graph/weave.py`):

```cypher
MATCH (t:Template {id: $id})<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)<-[:GOT]-(q:Question)
RETURN q.text, a.at, COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name } AS agents
```

Step 6 of the session runs that statement. The same graph holds the data's own schema
as nodes, so a stored query links to the fields it reads. "Why this answer?" is a path of no
fixed length from an answer to those fields, and a join route is a `SHORTEST` path over the
schema. In tables these are recursive queries over a model that has to be designed up front;
here they are the relationships already written. In a session, `/relate` prints the statement
behind any step.

## How an agent uses it (teach mode)

1. The agent calls `ask` with the user's question, word for word. A hit returns rows, the reading (one sentence on how the question was understood), a trust level (high, medium or low, computed from stored evidence) and any blind-spot note.
2. A miss returns a brief: the labels the question is about, their stored field meanings, the join route between them and the nearest stored queries.
3. The agent writes one query and calls `run`. shuttle refuses anything that is not read-only.
4. The agent calls `remember`. One independent check of the result decides whether the query is served to the next agent.

For a conclusion that took several queries the agent calls `note`, and later agents `find` it.
The agent writes the queries and teaches the memory; shuttle's own model calls are the small
judgments. Also served: `why`, `impact`, `recall`, `definitions`.

## Findings: a conclusion and the steps that led to it

A single query is cheap to write again; a conclusion that took several is not. In teach mode an
agent stores one with `note`: its text, the answers it rests on, and the ordered steps it took,
dead ends included (its flow). `find` searches findings with one Relate statement (full-text,
vector and graph lookups fused by rank) and returns each with its flow and a freshness status,
computed by running its queries again and comparing rows: `supported`, `rows_changed` or
`cannot_check`. `rerun` runs a flow again with one component changed, with no model call and no write
to the data. `why`, `impact` and `recall` list the findings that rest on a field or a stored query.
Steps 7 to 10 of `shuttle try` do this live. `uv run shuttle demo setup` also writes
`data/memory-findings.rl` with three findings from a recorded agent run; `uv run shuttle ui
--demo` shows them under More. Measured on 14 multi-step
tasks and 42 follow-ons: with findings, follow-ons had 5 points more facts right and took fewer
tool calls, at about twice the cost, and `rerun` went nearly unused: [docs/findings.md](docs/findings.md).

## How shuttle uses Relate

In a session, each step that searches an index or follows a path says so, and `/relate` prints
the statement. All Cypher is in `src/shuttle/graph/`, every value a parameter. Fourteen statements to paste into
a Relate shell, with their results on the recorded memory: [docs/memory-queries.md](docs/memory-queries.md).

| Relate feature | What it does for the user | File |
| --- | --- | --- |
| Quantified path patterns, `SHORTEST` | "Why this answer?" is one path from an answer to its judgments, query, evidence and fields. Join routes in a miss brief are shortest paths over the schema held as a graph. | `graph/provenance.py`, `graph/teach.py` |
| The landing view in one statement | Every thread of the weave (agent, question, answer, stored query) is one row of a single `MATCH` with `COLLECT` subqueries. | `graph/weave.py` |
| Recall along the graph | From one stored query to every answer that rested on it, who got it and which multi-step questions used it. | `graph/weave.py` |
| Second opinion by path | Another stored query that reads the same word or field differently is two hops away, through a field both read. | `graph/weave.py`, `recall.py` |
| Correction as one relationship | One `CORRECTS` edge marks every answer served from the old query; recompute follows the same path. Nothing is deleted. | `graph/weave.py` |
| What is not known yet | Fields no stored query reads, and questions asked and refused, each one statement. | `graph/weave.py` |
| The schema as a graph, and drift | Fields are nodes; a rename is found by diffing schema snapshots and stops the stored queries that read the old name. | `graph/schema.py`, `graph/drift.py` |
| Full-text, vector and graph search in one statement | Finds the stored query for a reworded question: full-text, vector and schema-graph lookups fused by rank. | `graph/retrieval.py` |
| Read-only classification | Every query, written by a model or taught by an agent, is classified by Relate before it runs. | `graph/store.py` |
| One portable file | The memory is one `.rl` file a team can copy. Relate's own MCP server can open it: `relate serve --mcp stdio --database data/memory.rl --read-only` (needs the `relate` binary; shuttle does not). | `graph/ledger.py`, `graph/dumpio.py` |

## Results

A `claude-haiku-5-5` agent on a synthetic company graph (5,098 nodes). Answers are scored by
comparing rows with a reference query's rows. Everything else: [docs/measurements.md](docs/measurements.md).

| What was measured | n | Result |
| --- | --- | --- |
| Against Relate's stock MCP server, first asks | 70 | stock server 54 right, shuttle 59 to 61. The cause is one rare relationship missing from the stock server's sampled schema. |
| Against a well-built plain agent (full schema, its own queries): first asks, then later asks in other words | 70, 68 | plain 62 and 58; shuttle 59 to 61 and 56 to 61 in six repetitions. Level within a few questions: 1 to 3 below on first asks, 2 below to 3 above on later asks. 28 to 43% of later asks came from memory. |
| Badly named schema (terse names, coded values) | 100 | plain agent 60 right, shuttle with field meanings drafted once ($0.37) 77, asked again 80. shuttle ran with its writer models, at $0.0094 per question against $0.0017. |
| One question in five wordings, 16 kinds of question | 80 | shuttle 70 right, one answer for all five wordings in 11 of 16 kinds; plain agent 61 to 63 right, 9 or 10 kinds. shuttle ran with its writer models, at about five times the cost. |

**Real public data.** On real public data with real cryptic names (one year of the NTSB aviation accident database, 18,579 nodes, columns such as `ev_highest_injury`, `far_part` and `inj_person_category`), a plain Haiku agent with the full schema already got 29 to 30 of 30 first asks right. shuttle could not beat it on accuracy, and it cost more per first ask: $0.0017 for teach mode and $0.0031 with drafted meanings, against $0.0012. Asking the same questions again from memory was the fastest condition (4.9 s median). The meanings `shuttle describe` drafted matched the NTSB's official data dictionary on 57 of 60 sampled fields (model-judged). Details: [docs/real-data.md](docs/real-data.md).

shuttle does not make a good agent smarter on a clean schema, and it did not cost less there
($0.0016 to $0.0034 per question against $0.0016 to $0.0017). It makes what agents learn
shared, explainable, consistent and correctable, and it clearly helps where the schema is hard
to read.

**What goes wrong.** Memory repeats a mistake as faithfully as a success, until someone or
something notices. That is why recall and blind-spot notes exist. In the recorded memory, 7
wrong answers were served from memory; notes flagged the stored query behind 4 of them and
missed the other 3. Of the 7 stored queries with a note, 3 had answers scored right, so a
note is a prompt to look, not a verdict. A correction puts another agent's reading in place;
it is not ground truth. Only 28 to 43% of reworded questions were answered from memory. All of this is
one synthetic company plus one public dataset; no real users' questions were tested, and most rows are a single run.

**Reproduce.** `uv run pytest` runs 726 tests with no key and no network. The agent benchmark
is in [bench/](bench/README.md); every command takes `--dry-run`, which prints the expected cost.

## What we learned

- **Agents reword questions, and that defeats a cache.** With our first tool description the
  agent reworded all but 7 of 115 questions. Telling it to pass them verbatim fixed reuse.
- **A shared memory spreads a mistake, and also makes it findable.** A plain agent makes the
  same mistake one answer at a time, where nobody can list them. Here it is one node with
  every answer that used it a short path away.
- **A sampled schema can hide a rare relationship.** At the sample size our agent chose,
  Relate's stock `get_schema` left out a relationship type that 74 of 515 tickets have.
  shuttle reads the schema whole once and keeps it in the memory graph.

## AI tools used

| Tool | Role |
| --- | --- |
| `google/gemini-decision-1` (OpenRouter Decisions API) | Every runtime judgment; its options and probabilities are stored. |
| `claude-haiku-5-5` (Anthropic API) | The agent in `shuttle try`; the benchmark agent and the findings benchmark's judge; one of the two query writers. |
| `claude-opus-5-5` (Anthropic API) | The other query writer (used by `shuttle ask` and `shuttle ui --live`, not by `shuttle try`); drafts field meanings. |
| `claude-sonnet-5-5` (Anthropic API) | A second benchmark agent (a 40-question subset, the findings benchmark); judge of drafted field meanings. |
| `minishlab/potion-base-8M`, `google/embeddinggemma-2` (local, optional) | Embeddings for search over large memories. |
| Claude Code | Wrote this repository's code, tests and documentation, and ran the measurements. |

## Licence and more

Apache-2.0, the licence Relate uses ([LICENSE](LICENSE)). Synthetic demo data
([data/README.md](data/README.md)). Online Retail II by Daqing Chen, UCI Machine Learning Repository (doi:10.24432/C5CG6D), CC BY 4.0. Subset converted to a graph by the shuttle project. More:
[docs/reference.md](docs/reference.md) (every command, trust, limits, a second SQLite store),
[docs/field-meanings.md](docs/field-meanings.md), [docs/demo-script.md](docs/demo-script.md).
