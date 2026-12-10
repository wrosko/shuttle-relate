# shuttle

shuttle is the shared memory of how a company's agents query its data: what one agent works
out, every agent can reuse, every answer comes with the path to why, and when a stored query
turns out to be wrong, the answers that used it can be listed and recomputed. The memory is
one [Relate](https://relatedb.ai) graph in a single file. An entry for the Relate by Neo4j
Hackathon.

![The first screen: three agents, a memory of 66 stored queries, and the company data it reads](docs/landing.png)

## For judges

shuttle keeps the queries agents work out in one Relate graph, each answer linked to the query
and fields behind it. Agents reuse each other's queries, and a wrong stored query is corrected
once, with every answer that used it listed and recomputed. Three commands, no key, only `uv`:

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync && uv run shuttle demo setup     # installs Relate; builds the data and the recorded memory
uv run shuttle demo run                  # the story in the terminal
uv run shuttle ui --demo                 # the same as pages: http://127.0.0.1:8765/
```

You will see what three agents left behind after 225 asks (66 stored queries, recorded, not
edited), one real mistake found and corrected across 5 answers, and a field rename caught.

| Criterion | Where it is answered |
| --- | --- |
| Use of Relate, connected context | [Why a graph](#why-a-graph); [How shuttle uses Relate](#how-shuttle-uses-relate) (feature, use, file); 14 statements to paste: [docs/memory-queries.md](docs/memory-queries.md) |
| Functionality | The commands above; [the six steps](#the-story-on-the-page-in-six-steps); [agents over MCP](#how-an-agent-uses-it-mcp-teach-mode); [findings](#findings-a-conclusion-and-the-steps-that-led-to-it) |
| Usefulness | [Results](#results), including where it does not win; multi-step tasks: [docs/findings.md](docs/findings.md#what-was-measured) |
| Documentation, reproducibility | [Reproduce](#results) (673 tests, no key); [bench/](bench/README.md); [docs/measurements.md](docs/measurements.md); [AI tools used](#ai-tools-used) |
| Creativity | A correction is one relationship, a second reading is two hops away, a finding keeps its dead ends |

## Why a graph

One agent read "Enterprise" as a plan tier, and the memory served that query to others. Which
answers were wrong, and who got them? In the memory graph that is one statement (abridged
from `RECALL` in `src/shuttle/graph/weave.py`):

```cypher
MATCH (t:Template {id: $id})<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)<-[:GOT]-(q:Question)
RETURN q.text, a.at, COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name } AS agents
```

On the recorded memory this returns the 4 answers served from that query; the full statement
adds the answer it was first kept from, 5 in all. The same graph holds the data's own schema
as nodes, so a stored query links to the fields it reads. "Why this answer?" is a path of no fixed length from an answer to those fields, and a
join route is a `SHORTEST` path over the schema. In tables these are recursive queries over a
model that has to be designed up front; here they are the relationships already written.

## The story on the page, in six steps

The page opens on one sentence and a five-box sketch (three agents, the memory, the data); "Follow one question" starts the story. Each step has one picture and one number; the rest is under "Show more".

1. **Reuse.** One agent's question is answered from a query another agent worked out. The path says why.
2. **A note.** support-bot read "Enterprise" as a plan tier. The memory served that query for 5 answers to 2 agents.
3. **The other reading.** Two hops away, finance-bot's stored query reads the same word as the customer's segment.
4. **One correction.** One correction marks all 5 answers and recomputes them with the other reading. No model call. Run once each on the data, the two readings sum to different totals (ARR 209,706 against 187,404, printed by `shuttle demo run`); that shows they differ, not which is right.
5. **The whole memory.** Drawn as three columns: questions by agent, the stored queries that answered them, the fields those read, with the story's stored query lit. Hover anything.
6. **A field is renamed.** 20 stored queries read `Customer.name`. All 20 are stopped before they serve a stale answer.

`uv run shuttle demo run` prints the same story in the terminal; the steps are at `#/step/1` to
`#/step/6`. How the memory was recorded, and what the correction fixed and did not:
[docs/demo-memory.md](docs/demo-memory.md).

## Live mode, with your keys

```sh
cp .env.example .env                     # fill in the two keys
uv run shuttle ui --demo --live          # an ask box over the demo company's data; memory starts empty
```

| Key in `.env` (repository root) | Provider | Model ids | Needed for |
| --- | --- | --- | --- |
| `OPENROUTER_API_KEY` | OpenRouter Decisions API | `google/gemini-decision-1` | every judgment: does a stored query fit, which value, does the result answer the question |
| `ANTHROPIC_API_KEY` | Anthropic API | `claude-opus-5-5`, `claude-haiku-5-5` | writing a query when memory has none (two writers must agree) |

Which mode needs which key: the recorded demo, none; a live ask on the page, both (small
judgments run on OpenRouter's Decisions API, which returns a choice with a probability; query
writing runs on Anthropic); an agent over MCP, only `OPENROUTER_API_KEY`. Click the first suggested question, then the
one that appears under the box: it is answered from memory. Cost: about $0.05 for the first
ask (most of it caches the schema once), $0.006 for each new question, $0.0002 for one from
memory; the page stops at $1.00. `uv run shuttle doctor` says which keys are set, never their values.

## Try it on your own graph

```sh
uv run shuttle describe --store yours.rl --ledger memory.rl   # optional: draft what each field means
uv run shuttle ui --store yours.rl --ledger memory.rl         # ask it questions; memory.rl fills up
```

`yours.rl` is any Relate store, opened read-only; only `memory.rl` is written. The schema is
read from the graph. `describe` cost $0.37 on 158 schema elements (`--dry-run` first).

## How an agent uses it (MCP, teach mode)

```json
{"mcpServers": {"shuttle": {"command": "uv", "args": ["run", "--directory", "/path/to/shuttle",
  "shuttle", "mcp", "--store", "/path/to/yours.rl", "--ledger", "/path/to/memory.rl"]}}}
```

1. The agent calls `ask` with the user's question, word for word. A hit returns rows, the reading (one sentence on how the question was understood), a trust level (high, medium or low, computed from stored evidence) and any blind-spot note.
2. A miss returns a brief: the labels the question is about, their stored field meanings, the join route between them and the nearest stored queries.
3. The agent writes one query and calls `run`. shuttle refuses anything that is not read-only.
4. The agent calls `remember`. One independent check of the result decides whether the query is served to the next agent.

This is teach mode: the agent writes the queries and teaches the memory, so shuttle itself
needs only `OPENROUTER_API_KEY`. Also served: `why`, `impact`, `recall`, `definitions`. One `.rl` file admits one open connection,
so stop the explorer before an agent uses the same `memory.rl`. More: [docs/mcp.md](docs/mcp.md).

## Findings: a conclusion and the steps that led to it

A single query is cheap to write again; a conclusion that took several is not. In teach mode an
agent stores one with `note`: its text, the answers it rests on, and the ordered steps it took,
dead ends included (its flow). `find` searches findings with one Relate statement (full-text,
vector and graph lookups fused by rank) and returns each with its flow and a freshness status,
computed by running its queries again and comparing rows: `supported`, `rows_changed` or
`cannot_check`. `rerun` runs a flow again with one component changed, with no model call and no write
to the data. `why`, `impact` and `recall` list the findings that rest on a field or a stored query.
`uv run shuttle demo setup` writes `data/memory-findings.rl` with three findings from a
recorded agent run; `uv run shuttle ui --demo` shows them under More. Measured on 14 multi-step
tasks and 42 follow-ons: with findings, follow-ons had 5 points more facts right and took fewer
tool calls, at about twice the cost, and `rerun` went nearly unused: [docs/findings.md](docs/findings.md).

## How shuttle uses Relate

All Cypher is in `src/shuttle/graph/`, every value a parameter. Fourteen statements to paste into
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

**Reproduce.** `uv run pytest` runs 673 tests with no key and no network. The agent benchmark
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
| `claude-opus-5-5`, `claude-haiku-5-5` (Anthropic API) | The two query writers; Opus also drafts field meanings; Haiku is the benchmark agent and the findings benchmark's judge. |
| `claude-sonnet-5-5` (Anthropic API) | A second benchmark agent (a 40-question subset, the findings benchmark); judge of drafted field meanings. |
| `minishlab/potion-base-8M`, `google/embeddinggemma-2` (local, optional) | Embeddings for search over large memories. |
| Claude Code | Wrote this repository's code, tests and documentation, and ran the measurements. |

## Licence and more

Apache-2.0, the licence Relate uses ([LICENSE](LICENSE)). Synthetic demo data
([data/README.md](data/README.md)). More:
[docs/reference.md](docs/reference.md) (every command, trust, limits, a second SQLite store),
[docs/field-meanings.md](docs/field-meanings.md), [docs/demo-script.md](docs/demo-script.md).
