# shuttle

shuttle is the shared memory of how a company's agents query its data: what one agent works
out, every agent can reuse, and every answer comes with the path to why.

The memory is one [Relate](https://relatedb.ai) graph. It holds each worked-out query, the
question it answered, who worked it out, why it is trusted and which fields it reads. That
makes an answer explainable (why), a schema change safer (what breaks is known first) and a
badly named schema usable (stored field meanings). An entry for the Relate by Neo4j Hackathon.

What you will see in the first five minutes:

1. One agent asks a new question. Two models each write a query, agree, and it is kept (about 6 s).
2. Another agent asks something similar in other words. It is answered from memory in about 1 s.
3. Click "Why this answer?" and "What breaks if…": both are path queries over the memory graph.

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). `uv sync` installs
Python 3.12 and every dependency, Relate included (`relate-db` from PyPI).

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync && uv run shuttle demo setup     # builds the synthetic company graph (about 2 s)
```

**Live, with your own keys** (after the two lines above; the real pipeline on an empty memory):

```sh
cp .env.example .env                     # fill in the two keys below
uv run shuttle ui --demo --live          # opens http://127.0.0.1:8765/ on an ask box
```

| Key (in `.env` at the repository root) | Provider | Model ids | Used for |
| --- | --- | --- | --- |
| `OPENROUTER_API_KEY` | OpenRouter Decisions API | `google/gemini-decision-1` | small judgments: does a stored query fit, which value, does the result answer the question |
| `ANTHROPIC_API_KEY` | Anthropic API | `claude-opus-5-5`, `claude-haiku-5-5` | writing a query when memory has none (two writers must agree) |

Click the first suggested question, then the one that appears under the box. Expected cost:
the first question of a session costs about $0.05 when the writers' prompt cache is cold;
about $0.04 of that is paid once to cache the schema, and the page shows it separately. Each new question after it
costs about $0.006, and one answered from memory about $0.0002. A five-minute session stays
under $0.15; the page stops at a $1.00 cap (`--spend-cap`). `uv run shuttle doctor` says
which keys are set, never their values.

**No keys** (after the same two lines; a recorded run of the same pipeline, replayed offline):

```sh
uv run shuttle ui --demo                 # the memory of three agents as a graph, and its story
uv run shuttle demo run                  # the same story in the terminal, then a ten-step replay
```

The page opens on a recorded memory: three agents, 225 asks, 66 stored queries
([how it was made](docs/demo-memory.md)). One agent read a word its own way and the memory
served that query to the others; the story shows the note on it, the second opinion two hops
away, one correction reaching all five answers, and what a renamed field breaks. To correct
a stored query yourself: `uv run shuttle recall TEMPLATE_ID --ledger data/memory.rl`.

The memory is an ordinary Relate file, so Relate's own MCP server can read it too (needs the
`relate` binary; shuttle does not):

```sh
relate serve --mcp stdio --database data/memory.rl --read-only
```

An agent connected to it can run the statements in
[docs/memory-queries.md](docs/memory-queries.md) directly.

Every model call in the ten-step replay comes from `data/demo/` (28 model calls, 6 of them
writer calls, recorded live, with their original cost and latency). A step that differs from
the recording fails the command. The page tells seven of the ten steps under "Step by step".

![A second agent's question answered from the query the first one worked out](docs/explorer.png)

## Try it on your own graph

```sh
uv run shuttle describe --store yours.rl --ledger memory.rl   # optional: draft what each field means
uv run shuttle ui --store yours.rl --ledger memory.rl         # ask it questions; memory.rl fills up
```

`yours.rl` is any Relate store file. `describe` needs `ANTHROPIC_API_KEY`; it reads samples
of your data and asks one model what each label, field and coded value means (`--dry-run` shows the calls first; it cost $0.37 and $0.41 in two runs on a
graph with 158 schema elements, about 105 s). Your graph is opened read-only; only `memory.rl` is written. Add
`--sql other.sqlite` to answer over a SQLite store as well.

To give the memory to an agent instead, put this in the agent's MCP configuration
(`.mcp.json` for Claude Code):

```json
{"mcpServers": {"shuttle": {"command": "uv", "args": ["run", "--directory", "/path/to/shuttle",
  "shuttle", "mcp", "--store", "/path/to/yours.rl", "--ledger", "/path/to/memory.rl"]}}}
```

A `.rl` file admits one open connection, so stop the explorer before an agent uses the same
`memory.rl`.

## How an agent uses it (MCP, teach mode)

An agent that calls shuttle can already write queries. So shuttle does not pay models to
write them: the agent teaches the memory, and the next agent reuses it.

1. The agent calls `ask` with the user's question, word for word. A hit returns rows, the
   reading used and a trust level in one call.
2. A miss returns a brief, not the whole schema: the labels the question is about with their
   stored field meanings, the join route between them (one `SHORTEST` path over the schema
   held as a graph), where the names in the question are stored, and the nearest stored
   queries as examples.
3. The agent writes one query and calls `run`. shuttle refuses anything that is not
   read-only, runs it under a timeout and row cap, and records who wrote it.
4. The agent calls `remember`. One independent check of the result decides whether the query
   is served to later questions. The next agent that asks this kind of question, in its own
   words, gets the answer from memory.

`shuttle mcp` serves seventeen tools, among them `why`, `impact`, `drift`, `definitions` and
`resolve` (choose between two readings). The server starts without keys. Details and a
by-hand walkthrough: [docs/mcp.md](docs/mcp.md). Without an agent (the explorer, `shuttle
ask`), two writer models write the query and it is kept only when their results agree.

## Results

One run each, on a synthetic company graph (5,098 nodes) unless a row says otherwise.
Answers are scored by comparing rows with a gold query's rows. The agent is
`claude-haiku-5-5`. Full tables, definitions and caveats:
[docs/measurements.md](docs/measurements.md).

| What was measured | n | Result | Where shuttle does not win |
| --- | --- | --- | --- |
| First asks, empty memory: agent with Relate's stock MCP server / agent with a plain run-query tool and the full schema / agent with shuttle | 70 | 54 (77.1%) at $0.0025 / 62 (88.6%) at $0.0017 / 63 (90.0%) at $0.0018 per question | Level with the plain agent: one question apart is noise. A re-run with `bench/` as committed gave plain 62 and shuttle 59 (84.3%, $0.0020): read it as level or a few points below. The stock server's schema is sampled at the size the agent chose; a full sample would likely close most of its gap (see What we learned, 3). |
| Later asks of the same kinds, in other words | 68 | stock 54 (79.4%), plain 58 (85.3%), shuttle 61 (89.7%) at $0.0015; 35% answered from memory | Only about a third came from memory, so the saving is small. The `bench/` re-run gave shuttle 56 (82.4%) at $0.0016, 40% from memory. |
| The same 70 questions asked again | 70 | 62 right at $0.0011 per question, 4.7 s median (plain agent: $0.0017, 7.8 s); 57% from memory | 4 of the 40 answers from memory were wrong: taught wrong, served again. |
| A second, differently prompted agent on the memory the first one taught | 70 | 25 answers (36%) came from memory, 24 of them right | It was right on 60 of 70 overall, below the plain agent's 62. |
| Badly named schema (cryptic twin of the same graph): plain agent / shuttle / shuttle with drafted field meanings / asked again | 100 | 60 / 63 / 77 / 80 right; drafting cost $0.37 once; 200 of 225 drafted meanings right (graded by a model) | Each cold question costs more ($0.0094 against $0.0017 for the plain agent). |
| One question in five wordings, 16 kinds of question: right answers, and kinds that got one answer for all five | 80 | shuttle 70 right, 11 of 16 kinds; plain agent 61 to 63 right, 9 or 10 of 16 in each of three repetitions | Five kinds still got more than one answer. shuttle ran with its writers here, at $0.0078 per question. |
| Without an agent (two writers), empty memory, then the same questions again | 282 | 221 right (78.4%) at $0.0040; again 226 right at $0.0003, 0.02 s median | In the agent comparison this mode was no more accurate than the plain agent (61 against 62 of 70) at six times the cost. It is for callers that cannot write queries. |
| Questions across the graph and a SQLite store: nothing stored / with stored queries | 20 | 13 of 20 / 20 of 20 right | On a public graph (Northwind) the whole loop got 12 of 30 exactly right. |

The agent comparisons are reproducible with the benchmark in [bench/](bench/README.md):
the agent loop, the four tool sets (plain, shuttle writers, shuttle teach, Relate's stock MCP
server), the scorer, the question sets with gold and the consistency metric. For example:
`cd bench && uv run python -m agent_bench run --arm shuttle --mode teach --set single`. Every
command has `--dry-run`, which prints the expected cost. Summary tables of all recorded runs
are in `bench/summary/`. The full head-to-head is in
[docs/measurements.md](docs/measurements.md#the-agent-benchmark): writers mode, Haiku and
Sonnet, compound questions, the repeat stream and a hand check.

## How shuttle uses Relate

All Cypher is in `src/shuttle/graph/`, and every value travels as a parameter. Five
statements you can paste into a Relate shell are in
[docs/memory-queries.md](docs/memory-queries.md).

| Relate feature | What it does for the user | File |
| --- | --- | --- |
| Quantified path patterns and `SHORTEST` | "Why this answer?" is one path query from an answer to its judgments, query, evidence and fields. "What breaks if…" walks the same links backwards from a field. Join routes for a miss brief are shortest paths over the schema. | `graph/provenance.py`, `graph/drift.py`, `graph/teach.py` |
| Full-text, vector and graph search in one statement | Finds the stored query for a reworded question: five search arms fused by rank in a single Cypher statement. The right query was in the top 15 for 94 to 98% of 174 test queries with a real embedder (150 to 448 stored queries). | `graph/retrieval.py`, `graph/teach.py` |
| The schema as a graph | Labels, fields and relationship types are nodes. Each stored query links to the fields it reads, so a change to one field reaches the queries that read it. | `graph/schema.py`, `graph/teach.py` |
| `Definition` nodes with `SET_BY` | What a field or a business term means, with who set it (a model's draft, a named person, an agent's chosen reading) and what rests on it. A correction supersedes; nothing is deleted. | `graph/meanings.py` |
| Drift by graph diff | The live schema is compared with the stored one. A rename is inferred from sampled values, and queries that read the old name are stopped, not served stale. | `graph/drift.py` |
| Read-only classification | Any query, written by a model or taught by an agent, is classified by Relate before it runs. A write is refused. | `graph/store.py` |
| Single-file stores | The data graph is one `.rl` file opened read-only; the memory is another. A team's memory is a file it can copy. | `graph/store.py`, `graph/ledger.py` |
| Portable dumps | The demo graph ships as a dump with content hashes; `demo setup` loads and verifies it. | `graph/dumpio.py` |

## What we learned

1. **Agents reword questions, and that defeats a cache.** With our first tool description the
   agent passed the user's question on unchanged for 7 of 115 questions, so little was
   reused. Telling it to "pass the question verbatim" fixed reuse. A second agent with its
   own prompt still got 36% of its answers from the first agent's memory.
2. **Drafted field meanings help on badly named schemas, not on clean ones.** On the cryptic
   twin they moved 63 right of 100 to 77. On the clearly named graph schema notes made no
   measurable difference (80 against 83 of 100).
3. **A sampled schema can hide a rare relationship; a remembered full schema does not.**
   Relate's stock `get_schema` samples, which keeps it fast on large graphs. At the sample
   size our agent chose it left out one relationship type that 74 of 515 tickets have. On
   the questions that need it the agent got 18 of 39 right against 34 of 39 with the full
   schema; on all other questions the two were level (123 against 124 of 139). Asking for a
   full sample would likely close the gap. shuttle builds on the same schema procedures,
   reads the schema whole once and keeps it in the memory graph.

## Limitations

- A plausible wrong query can be taught. One check of its result decides whether it is
  served, and that check judges plausibility, not truth: one taught query that counted
  tickets by a wider rule passed and was served twice at trust `medium`.
- Reuse needs recurring questions. About a third of reworded questions hit memory; on
  public benchmark questions with no repeats, almost none do.
- Everything convincing here is on one synthetic company. On Northwind the whole loop got
  12 of 30 exactly right. No real users' questions were tested.
- Every number is a single run of a non-deterministic pipeline. No person checked answers.
- Two writers agreeing means a shared reading, not a correct one.
- Who asked is recorded when the caller passes `caller` (every asking tool, `run`, `remember`,
  `resolve`) or, for `ask*`, when the MCP client names itself at initialize; otherwise it is
  not recorded.
- One `.rl` file admits one open connection: one process per memory store. The second store
  is SQLite only.

## AI tools used

| Tool | Role |
| --- | --- |
| `google/gemini-decision-1` (OpenRouter Decisions API) | Every runtime judgment; its options and probabilities are stored. |
| `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API) | The two query writers; `claude-opus-5-5` also drafts field meanings. |
| `minishlab/potion-base-8M`, `google/embeddinggemma-2` (local, optional) | Embeddings for the search over large memories; a hashed bag of words stands in without them. |
| Claude Code | Wrote this repository's code, tests and documentation, and ran the measurements. |

## Licence

Licensed under Apache-2.0, the licence Relate uses; see
[LICENSE](LICENSE). The demo data is synthetic; see [data/README.md](data/README.md).

More: [docs/reference.md](docs/reference.md) (how a question is answered, trust, every
command, more than one store), [docs/field-meanings.md](docs/field-meanings.md),
[docs/mcp.md](docs/mcp.md), [docs/demo-script.md](docs/demo-script.md),
[docs/explorer-design.md](docs/explorer-design.md).
