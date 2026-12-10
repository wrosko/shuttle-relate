# Submission text and owner's checklist

Text for the Relate by Neo4j Hackathon form, and the steps only the repository owner can
take. Every number below is copied from the [README](../README.md),
[measurements.md](measurements.md), [findings.md](findings.md) or [real-data.md](real-data.md),
where it has its n and caveats.

## Tagline

A shared memory of the queries agents write over company data.

## Description (about 200 words)

shuttle is the shared memory of how a company's agents query its data: what one agent works
out, every agent can reuse, every answer comes with the path to why, and when a stored query
turns out to be wrong, the answers that used it can be listed and recomputed.

The memory is one Relate graph in a single file, served to agents over MCP. An agent asks in
plain words. If the memory holds a query for that kind of question, the answer comes back with
the reading used. If not, the agent writes the query, shuttle checks the result once and keeps
it, and the next agent reuses it. Questions, answers, stored queries, the data's fields and
corrections are all nodes, so "why this answer?", "which answers used this query?" and "what
reads this field?" are path queries.

The demo opens on a recorded memory: three agents, 225 asks, 66 stored queries. One agent read
"Enterprise" as a plan tier, and the memory served that query for 5 answers. shuttle notes it,
finds another agent's reading two hops away, and one correction recomputes all 5 answers with no
model call.

Agents can also keep a finding: a conclusion, the answers it rests on and the steps that led to
it, dead ends included. A finding whose underlying rows change is flagged.

## How it uses Relate

All Cypher is in `src/shuttle/graph/`, every value a parameter.

| Feature | What it does | Where |
| --- | --- | --- |
| Quantified path patterns, `SHORTEST` | "Why this answer?" is one path from an answer to its judgments, query, evidence and fields. Join routes handed to an agent on a miss are shortest paths over the schema, stored as a graph. | `graph/provenance.py`, `graph/teach.py` |
| `MATCH` with `COLLECT` subqueries | The whole memory (agent, question, answer, stored query) as one statement. | `graph/weave.py` |
| Recall along the graph | From one stored query to every answer that rested on it and who got it. | `graph/weave.py` |
| Second opinion by path | Another stored query that reads the same word or field differently is two hops away, through a field both read. | `graph/weave.py`, `recall.py` |
| Correction as one relationship | One `CORRECTS` edge marks every answer served from the old query; recompute follows the same path. Nothing is deleted. | `graph/weave.py` |
| The schema as a graph, and drift | Fields are nodes. A rename is found by diffing schema snapshots, and the stored queries that read the old name stop being served. | `graph/schema.py`, `graph/drift.py` |
| Full-text, vector and graph search in one statement | A reworded question finds its stored query; `find` finds a finding through text, vector, field, entity, question and dead-end arms fused by rank. | `graph/retrieval.py`, `graph/findings.py` |
| Read-only classification | Every query, written by a model or taught by an agent, is classified by Relate and must be read-only before it runs. | `graph/store.py` |
| One portable file | The memory is one `.rl` file. Relate's own MCP server can open it read-only. | `graph/ledger.py`, `graph/dumpio.py` |

Fourteen of these statements, ready to paste into a Relate shell with their results on the
recorded memory: [memory-queries.md](memory-queries.md).

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API): every runtime judgment (does a stored
  query fit, which value, does the result answer the question), stored with its probabilities.
- `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API): the two query writers used when no
  agent writes the query. Opus drafts field meanings. Haiku is the benchmark agent, the three
  recorded agents, and the judge of the findings benchmark.
- `claude-sonnet-5-5` (Anthropic API): a second benchmark agent (a 40-question subset and the
  findings benchmark), and the judge of drafted field meanings.
- `minishlab/potion-base-8M` and `google/embeddinggemma-2` (local, optional): embeddings for
  search over large memories.
- Claude Code: wrote the code, tests and documentation, and ran the measurements.

## What was measured

A `claude-haiku-5-5` agent on a synthetic company graph (5,098 nodes) unless stated. Answers are
scored by comparing rows with a reference query's rows.

Single questions:

- Against Relate's stock MCP server, 70 first asks: stock server 54 right, shuttle 59 to 61. The
  cause is one rare relationship missing from the stock server's sampled schema.
- Against a well-built plain agent (full schema, its own queries), 70 first asks and 68 later
  asks in other words, six repetitions: plain 62 and 58, shuttle 59 to 61 and 56 to 61. Level
  within a few questions, and not cheaper ($0.0016 to $0.0034 per question against $0.0016 to
  $0.0017). 28 to 43% of later asks came from memory.
- Badly named schema, 100 questions: plain agent 60 right, shuttle with field meanings drafted
  once ($0.37) 77, asked again 80, at $0.0094 per question against $0.0017.
- One question in five wordings, 16 kinds, 80 asks: shuttle 70 right and one answer for all five
  wordings in 11 of 16 kinds; plain agent 61 to 63 right, 9 or 10 kinds; shuttle at about five
  times the cost.
- Real public data (NTSB aviation accidents, 18,579 nodes, cryptic column names): a plain agent
  already got 29 to 30 of 30 first asks right. shuttle did not beat it and cost more per first
  ask ($0.0017 teach mode, $0.0031 with drafted meanings, against $0.0012). Drafted meanings
  matched the official data dictionary on 57 of 60 sampled fields (model-judged).

Multi-step tasks with findings (14 tasks, 42 follow-ons):

- Follow-ons had more facts right with findings than with a plain agent: Haiku 92% against 87%,
  Sonnet 86% against 81%, in fewer tool calls (4.1 against 5.3, 2.8 against 4.6), at about twice
  the cost per task ($0.0044 against $0.0022, $0.050 against $0.028).
- When the data under them changed, every stored finding whose answers changed was flagged
  `rows_changed` (8 of 8 in one run, 7 of 7 in the other).
- `rerun`, which replays a recorded flow with one value changed, went nearly unused: on the
  follow-ons it fitted best, Haiku called it 0 times in 28 and Sonnet once in 14.
- Teach mode without findings did worse than plain on these tasks (82% against 87%).

Where it falls short: memory repeats a mistake as faithfully as a success until something
notices; in the recorded memory, notes flagged the stored query behind 4 of 7 wrong answers
served from memory and missed 3. A correction puts another agent's reading in place, not ground
truth. All of this is one synthetic company plus one public dataset, mostly single runs, and no
real users' questions.

## How to reproduce

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync && uv run shuttle demo setup     # no key
uv run shuttle demo run                  # the story in the terminal
uv run shuttle ui --demo                 # the explorer; findings under More
uv run pytest                            # 673 tests, no key, no network
```

The agent benchmark is in [bench/](../bench/README.md); every command takes `--dry-run`, which
prints the expected cost. Live mode needs `OPENROUTER_API_KEY` and `ANTHROPIC_API_KEY` in
`.env` (see the README).

## What is next

- Notes for more kinds of mistake. Today a note sees values and words, not date boundaries or
  a missing filter.
- Let the person who corrects supply a value the old answers do not hold, so more corrections
  can be recomputed.
- Raise the share of reworded questions answered from memory (28 to 43% today).
- A shorter first reply from `find`, with the flow fetched on request, to bring its cost down.
- Live mode with one key.
- A real company's graph and real users' questions.

## Owner's checklist

Only the owner can do these:

1. The first commit carries a personal email address as author; the other commits use a
   GitHub no-reply address. Rewrite that commit's author before the repository goes public,
   or accept it.
2. Delete the merged remote branches (`git ls-remote --heads origin` lists them). Some branch
   names carry ticket ids from a private tracker. Merged pull requests keep showing their
   branch names after the branches are gone.
3. Check the OpenRouter and Anthropic credit before judging starts.
4. Record the two-minute video by following [demo-script.md](demo-script.md).
5. Make the repository public and add the GitHub topic `relate`. Keep it public through
   2026-12-17.
6. Open the README on github.com once it is public and check that the screenshot shows.
7. Submit the form with the repository link, this text and the video, before
   Friday 2026-12-11 18:00 PST.
