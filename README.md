# shuttle

shuttle is a shared memory layer for agents that query company data.

- An agent works out the Cypher for a question. shuttle stores the query in a
  [Relate](https://relatedb.ai) graph, linked to the question, the agent, the answer, the
  checks it passed and the data fields it reads.
- A later agent asks the same thing in other words. It is served the stored query, run on the
  data as it is now.

The memory is one graph, so each of these is a single Cypher statement:

- why an answer was given;
- which answers and agents used a stored query that turned out to be wrong. One correction
  marks them and reruns them, and the old ones stay on record;
- whether a stored multi-step conclusion still holds.

The whole memory lives in a single Relate file. Built for the Relate by Neo4j Hackathon.

## Run it

You need:

- [`uv`](https://docs.astral.sh/uv/);
- an Anthropic key, for the agent (`claude-haiku-5-5`);
- an OpenRouter key, for the memory's judgments (`google/gemini-decision-1`).

Run every command from the repository folder.

```sh
git clone https://github.com/wrosko/shuttle-relate && cd shuttle-relate
uv sync                                  # installs Relate and the rest
cp .env.example .env                     # put the two keys in it
uv run shuttle try --web                 # opens http://127.0.0.1:8766/
```

On the page:

- **Left:** the data's schema, or the memory graph ("Company data | Memory").
- **Right:** the current question, its answer, and one line about the memory.
- **Run**, on the black band, runs the next suggested step with a real agent. Every
  step is live, so wording and timings vary from run to run.
- **More to try**, beside "n of N", lists further questions grouped by what should happen.
  "Run all" runs them one after another.
- **Company · Retail · NTSB**, top left, switches the running page to another data set, each
  with its own memory and steps: three months of a real UK gift wholesaler's invoices, or one
  year (2022) of the NTSB aviation accident database. `--data retail` or `--data ntsb` starts
  there.

Cost and checks:

- The ten suggested steps cost about $0.013. The session stops at $1 (`--budget`).
- `uv run shuttle doctor` says which keys are set without printing them, and prints
  "try        ready" once both are. Its lines under "optional" are for the keyless recording.
- `uv run shuttle try --dry-run` prints what would be used and calls nothing.

Other ways in:

- **Terminal:** the same session without `--web`. The page in detail, the terminal commands,
  your own questions and your own Relate store: [docs/session.md](docs/session.md).
- **No keys:** a recorded replay, [docs/demo-memory.md](docs/demo-memory.md).
- **Claude Code or another MCP client:** [docs/mcp.md](docs/mcp.md).

![Step 1: a memory miss, worked out on the data; 26 rows; the new stored query lit in the memory graph with the fields it reads](docs/img/live-worked-out.jpg)

![Step 2: another agent's wording matched to the stored question, with the work it skipped struck through](docs/img/live-from-memory.jpg)

![After one invoice was marked paid: the same stored query on the changed data, "Changed", the old figure struck through beside the new one](docs/img/live-changed.jpg)

![The memory after the ten steps and "Run all": 15 stored queries, 2 conclusions and 30 questions, with the fields they read and the askers](docs/img/live-memory.jpg)

## Why a graph

A reworded question finds its stored query through one statement that fuses full-text, vector
and graph search by rank (`HYBRID` in `src/shuttle/graph/retrieval.py`, trimmed):

```cypher
CALL {
  MATCH (t:Template) SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k) SCORE AS s
  ...
  UNION ALL
  MATCH (t:Template) SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k) SCORE AS s
  ...
  UNION ALL
  MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $ke) SCORE AS es
  MATCH (t:Template)-[:USES]->(e)
  ...
}
WITH t, sum(part) AS score
...
```

The third arm goes through the graph and finds a stored query by the data fields it reads. The
path to why, recall of a wrong query and the freshness check are single statements too;
fourteen of them, to paste into a Relate shell: [docs/memory-queries.md](docs/memory-queries.md).

## The ten suggested steps

| Step | What happens | What the page shows |
| --- | --- | --- |
| 1 | support-agent asks which customers have overdue invoices. The memory is empty. | "Worked out now": the labels the query names lit on the data, the rows, a mark in the memory line; the left panel switches to Memory and lights the new stored query with the fields it reads. |
| 2 | finance-agent asks the same in other words. | "From memory": "same as" the stored question, who taught it, the work it skipped struck through; in the memory graph the asker, question, stored query and its fields light green. |
| 3 | Why this answer. | "Path in memory": numbered stages in the right column (Search, Judge, Values, Run, Check, Path); Run and Path open to their Relate statement, Judge, Values and Check to the decision as recorded; the left panel switches to Memory and lights the path from the asker through the question to the stored query and the fields it reads. |
| 4 | finance-agent asks about "enterprise accounts": a customer segment and also a plan tier in this data. | "Worked out now", and under it "read as segment = Enterprise" or the other reading: the one the agent stored. |
| 5 | ops-agent asks the same in other words. | "From memory": the same "read as" line, right or wrong. |
| 6 | A person says the other reading was meant. The agent stores it; the answers that used the old query are marked and rerun, and the old ones are kept. | "Corrected": the phrase, "read as" and "now" with both figures, the earlier answers run again; in the memory graph the two stored queries joined by CORRECTS, the new one plum and the old one hollow. |
| 7 | finance-agent investigates what the overdue invoices have in common. | "Worked out now": the written conclusion, its queries listed as kept steps, a diamond (a stored conclusion) in the memory line. |
| 8 | ops-agent asks where the overdue money is concentrated. | "Checking it still holds", then "From a stored conclusion": its queries run again on the data; the stored conclusion lights in the memory graph. |
| 9 | The largest debtor pays, in the session's working copy. The memory only finds out when it is next asked. | "The data changes", "Changed", and who paid. |
| 10 | support-agent asks the question from step 8. | "Conclusion out of date" in amber with what differed; the agent runs the steps again and stores a new conclusion. |

## The same words, read two ways

A correction can be for everyone (step 6) or for one asker.

- `/correct --for me TEXT` (or `recall` with `scope: "me"`) keeps the stored query for
  everyone else and adds the asker's own reading beside it.
- In the graph, the new stored query points at the old one with `ALTERNATIVE_TO`, and the
  asker's `Agent` node points at the new one with `READS_AS`.
- Only that asker's earlier answers are run again.
- `--for team` does the same for a `Team` (`/as NAME@TEAM`).
- On `ask`, after the matcher picks a stored query, one statement walks from the asker to the
  reading they hold, then their team's, then everyone's (`LOOKUP` in
  `src/shuttle/graph/readings.py`, quoted in [docs/reference.md](docs/reference.md)).

`uv run shuttle try --tour readings` runs it. Two of its steps in the terminal:

```text
[ops-agent] What is the overdue balance for enterprise accounts?
         your reading: plan tier; everyone else gets segment
         2          4         11,950.40
[finance-agent] What is the overdue balance for enterprise accounts?
         everyone's reading: segment; 1 other (ops-agent) reads it as plan tier
         1          1         8,624.00
```

- The rows are accounts, overdue invoices and the overdue balance.
- Both answers came from memory.
- Which reading is everyone's depends on what the first agent picked (the segment, in all
  three of our runs).
- Rewordings by ops-agent reached its own reading in 6 of 6 tries. How it was run:
  [docs/live-demo.md](docs/live-demo.md).

## How shuttle uses Relate

- **Mode:** single file. The memory is one `.rl` file and the data is another.
- **Why:** a team can copy the memory file, share it between agents, and open it read-only
  from a second process to inspect it.
- **Where the stores are:** `uv run shuttle try --web` builds `data/live/company.rl` (data)
  and `data/live/company-memory.rl` (memory) on first run, from `data/company-small.jsonl.gz`.
- **Without keys:** `uv run shuttle demo setup` loads a recorded memory from
  `data/demo/memory.jsonl.gz` into `data/memory.rl`, and `uv run shuttle ui --demo` opens it.
  `.rl` files are built locally and git-ignored; the repo ships their contents as dumps.

| Relate feature | What it does here | Where |
| --- | --- | --- |
| One `.rl` file, Cypher with parameters | The memory is one file a team can copy. All Cypher on the memory graph is in `src/shuttle/graph/`; values are passed as parameters. | `graph/ledger.py`, `graph/store.py` |
| Full-text, vector and graph search in one statement | `HYBRID`: a reworded question finds its stored query. In the default install the vector is a hashed bag of words; learned embeddings are an optional extra (`embed`). | `graph/retrieval.py` |
| Quantified path patterns, `SHORTEST` | "Why this answer" is a path from an answer to its query, evidence and fields. Join routes in a miss brief are shortest paths over the schema. | `graph/provenance.py`, `graph/teach.py` |
| Recall and correction along relationships | From a stored query to every answer and agent that used it. A correction adds a `CORRECTS` relationship and keeps the old query; rerun answers point back by `RECOMPILED_FROM`; a refreshed conclusion `SUPERSEDES` the old one. | `graph/weave.py`, `graph/findings.py` |
| Readings per asker | From the asker to their own reading, their team's, or everyone's, over the stored queries joined by `ALTERNATIVE_TO` and `CORRECTS`: one statement with variable-length paths and `COLLECT {}` subqueries. | `graph/readings.py` |
| `COLLECT {}`, `COUNT {}`, `EXISTS {}` | The whole memory (agent, question, answer, stored query) as one statement; overlap between stored queries; what may be served. | `graph/weave.py`, `graph/teach.py`, `graph/retrieval.py` |
| Schema procedures | `db.schema.*` loads the data's schema into the memory as nodes; snapshots are diffed to find a renamed field, and stored queries that read the old name stop being served. | `graph/schema.py`, `graph/drift.py` |
| `classify` | Every statement an agent or model writes is classified before it runs; anything not read-only is refused. | `graph/store.py` |
| Read-only open from a second process | `shuttle store query FILE 'CYPHER'` reads the session's data file while the session runs. | `cli.py` |

## Results

Measured 2026-12-09 with a `claude-haiku-5-5` agent, before a behaviour change on 2026-12-10;
not rerun. Detail and caveats: [docs/measurements.md](docs/measurements.md).

- Single questions against a plain agent with the full schema: within a few questions of it (59 to 61 of 70 first asks against 62), and it cost no less.
- Against Relate's stock MCP server: 59 to 61 of 70 against 54, because its sampled schema missed a rare relationship.
- Badly named schema: 77 of 100 with drafted field meanings against 60, at $0.0094 per question against $0.0017.
- Live sessions ([docs/live-demo.md](docs/live-demo.md)): an answer from memory took 2.0 to 5.7 s, one worked out with a single query 4.2 to 9.1 s (live sessions on 2026-12-10, three data sets).

Limits:

- Memory repeats a mistake until someone corrects it.
- 28 to 43% of reworded questions came from memory.
- A correction is only as right as the person who made it.
- The benchmarks cover one synthetic company and one public data set (NTSB), mostly single
  runs, no real users.

More: multi-step findings, [docs/findings.md](docs/findings.md); real data,
[docs/real-data.md](docs/real-data.md).

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API) makes every runtime judgment; its
  probabilities are stored.
- `claude-haiku-5-5` is the agent in `shuttle try`, the benchmark agent and the findings
  benchmark's judge.
- `claude-opus-5-5` and `claude-haiku-5-5` are the query writers outside `shuttle try`; Opus
  drafts field meanings.
- `claude-sonnet-5-5` was a second benchmark agent and the judge of drafted meanings.
- `minishlab/potion-base-8M` and `google/embeddinggemma-2` are optional local embedders.
- Claude Code wrote the code, tests and documentation, and ran the measurements.

## Tests, licence, data

- **Tests:** `uv run pytest` prints "903 passed, 4 skipped" on a fresh clone, with no key and
  no network (the 4 download weights or call models and are opt-in). The agent benchmark is in
  [bench/](bench/README.md).
- **Reference:** every command and file, [docs/reference.md](docs/reference.md).
- **Licence:** Apache-2.0 ([LICENSE](LICENSE)).
- **Demo company:** synthetic ([data/README.md](data/README.md)).
- **Retail data:** Online Retail II by Daqing Chen, UCI Machine Learning Repository
  (doi:10.24432/C5CG6D), CC BY 4.0. Subset converted to a graph by the shuttle project.
- **NTSB data:** the NTSB aviation accident database is public domain
  ([data/ntsb/README.md](data/ntsb/README.md)).
