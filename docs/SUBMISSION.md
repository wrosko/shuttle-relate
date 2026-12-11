# Submission text

Text for the Relate by Neo4j Hackathon form. Every number below is copied from the
[README](../README.md), [measurements.md](measurements.md), [findings.md](findings.md),
[real-data.md](real-data.md) or [live-demo.md](live-demo.md), where it has its n and caveats.

## Tagline

A memory, in one Relate graph, of the queries agents write over company data.

## Description

shuttle is a shared memory for AI agents that query a company's data. When an agent works out
the Cypher for a question, shuttle stores the query in a Relate graph, linked to the question,
the agent, the answer, the checks it passed and the data fields it reads. A later agent that
asks the same thing in other words is served the stored query, run on the data as it is now.
Because it is one graph, three things are single statements: why an answer was given; which
answers and agents used a stored query that turned out to be wrong (one correction marks and
reruns them, nothing is deleted); and whether a stored multi-step conclusion still holds.

`uv run shuttle try --web` runs a live ten-step session with a real agent on your own keys for
about $0.013. On single questions shuttle measured level with a plain agent on accuracy and
was not cheaper; what it adds is reuse across agents, a path to why, and one-place correction.

The page shows the data's schema, the current question with its answer, and one line about
the memory, and steps through ten suggested questions and actions with a button.

## Demo

Working demo, run by the judge with their own keys (Anthropic and OpenRouter):

```sh
git clone https://github.com/wrosko/shuttle-relate && cd shuttle-relate
uv sync && cp .env.example .env          # put the two keys in .env
uv run shuttle try --web                 # a local page: click the suggested steps, or ask your own
```

The video follows [demo-script.md](demo-script.md) and shows the same session. What is
prepared in it and what is not, and how it was checked: [live-demo.md](live-demo.md).

## Relate features used

- **One `.rl` file.** The memory is one Relate file a team can copy. All Cypher on the memory
  graph is in `src/shuttle/graph/`, and values are passed as parameters.
- **Full-text, vector and graph search in one statement** (`HYBRID`, `graph/retrieval.py`):
  a reworded question finds its stored query through three arms fused by rank, the third
  reaching stored queries through the data fields they read. In the default install the
  vector is a hashed bag of words; learned embeddings are an optional extra (`embed`).
- **Quantified path patterns and `SHORTEST`**: "why this answer" is a path from an answer to
  its query, judgments, evidence and fields (`graph/provenance.py`); the join routes handed to
  an agent on a miss are shortest paths over the schema (`graph/teach.py`).
- **Recall and correction along relationships** (`graph/weave.py`): from a stored query to
  every answer and agent that used it. A correction adds a `CORRECTS` relationship in place of
  a delete, and each rerun answer points back to the old one by `RECOMPILED_FROM`. A
  conclusion refreshed after its data changed `SUPERSEDES` the old one (`graph/findings.py`).
- **Readings per asker** (`graph/readings.py`): one wording can have several stored queries.
  Another reading is a stored query linked by `ALTERNATIVE_TO`; an agent or a team that reads
  the words that way has a `READS_AS` relationship to it, and one statement walks the family
  of readings (`ALTERNATIVE_TO|CORRECTS*0..8`) to serve each asker its own.
- **`COLLECT {}`, `COUNT {}` and `EXISTS {}` subqueries**: the whole memory (agent, question,
  answer, stored query) as one statement (`graph/weave.py`), overlap between stored queries
  (`graph/teach.py`), what may be served (`graph/retrieval.py`).
- **Schema procedures** (`db.schema.*`): the data's schema is held in the memory as a graph
  (`graph/schema.py`); snapshots are diffed to find a renamed field, and stored queries that
  read the old name stop being served (`graph/drift.py`).
- **`classify`**: every statement an agent or a model writes is classified before it runs,
  and anything not read-only is refused (`graph/store.py`).
- **Read-only open from a second process**: `shuttle store query FILE 'CYPHER'` reads the
  session's data file while the session runs.

Fourteen statements over the memory graph, ready to paste into a Relate shell with their
results on the recorded memory: [memory-queries.md](memory-queries.md).

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API): every runtime judgment (does a stored
  query fit, which value, does the result answer the question), stored with its probabilities.
- `claude-haiku-5-5` (Anthropic API): the agent in the live session (`shuttle try`), the
  benchmark agent, the three recorded agents, and the judge of the findings benchmark.
- `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API): the two query writers used when no
  agent writes the query. Opus drafts field meanings.
- `claude-sonnet-5-5` (Anthropic API): a second benchmark agent (a 40-question subset and the
  findings benchmark), and the judge of drafted field meanings.
- `minishlab/potion-base-8M` and `google/embeddinggemma-2` (local, optional): embeddings for
  search over large memories.
- Claude Code: wrote the code, tests and documentation, and ran the measurements.

## What was measured

A `claude-haiku-5-5` agent on a synthetic company graph (5,098 nodes) unless stated; answers
scored by comparing rows with a reference query's rows. The single-question figures were
measured 2026-12-09, before a behaviour change on 2026-12-10, and not rerun; the multi-step
figures on 2026-12-09 and 10.

- Against a plain agent with the full schema, 70 first asks: shuttle 59 to 61 right, plain 62.
  Not cheaper ($0.0016 to $0.0034 per question against $0.0016 to $0.0017). 28 to 43% of
  reworded later asks came from memory.
- Against Relate's stock MCP server, 70 first asks: shuttle 59 to 61, stock server 54 (its
  sampled schema missed a rare relationship).
- Badly named schema, 100 questions: 77 right with field meanings drafted once, plain 60, at
  $0.0094 per question against $0.0017.
- Real public data (NTSB, 18,579 nodes): a plain agent already got 29 to 30 of 30; shuttle did
  not beat it and cost more per first ask.
- Multi-step tasks (14 tasks, 42 follow-ons): with stored findings, follow-ons had about 5
  points more facts right in fewer tool calls, at about twice the cost.
- Live session timing ([live-demo.md](live-demo.md)): an answer
  from memory took 2.0 to 5.7 s, one worked out with a single query 4.2 to 9.1 s (live sessions on 2026-12-10, three data sets).

Limits: memory repeats a mistake until something notices; a correction is another reading,
not ground truth; one synthetic company plus one public data set, mostly single runs, no real
users' questions.

## How to reproduce

```sh
git clone https://github.com/wrosko/shuttle-relate && cd shuttle-relate
uv sync && cp .env.example .env          # the two keys
uv run shuttle try --web                 # the live session; all ten steps cost about $0.013
uv run shuttle try --web --data ntsb     # the same on real public data (NTSB, 2022)
uv run shuttle try                       # the same session in the terminal
uv run pytest                            # 903 passed, 4 skipped (opt-in); no key, no network
```

Without keys, a recording: `uv run shuttle demo setup && uv run shuttle demo run`, or
`uv run shuttle ui --demo` for the same as pages. The agent benchmark is in
[bench/](../bench/README.md); every command takes `--dry-run`, which prints the expected cost.

## What is next

- Notes for more kinds of mistake. Today a note sees values and words, not date boundaries or
  a missing filter.
- Let the person who corrects supply a value the old answers do not hold, so more corrections
  can be recomputed.
- Raise the share of reworded questions answered from memory (28 to 43% today).
- A shorter first reply from `find`, with the flow fetched on request, to bring its cost down.
- Live mode with one key.
- A real company's graph and real users' questions.
