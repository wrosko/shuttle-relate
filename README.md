# shuttle

shuttle lets a company's AI agents ask plain-language questions of a
[Relate](https://relatedb.ai) graph over MCP, and get one of three things back: rows with the
reading used and a trust level; two readings to choose from; or a refusal that says what is
missing. It is for teams whose agents ask the same kinds of questions again and again, and
who must not be handed a guessed answer.

The idea: every expensive judgment (a written query, a choice between readings, a correction)
is paid for once, stored in one Relate memory graph, and reused cheaply. The memory graph also
holds the evidence behind each stored query, so shuttle can say why an answer was given, and
what a schema change would break.

An entry for the Relate by Neo4j Hackathon. Licensed under Apache-2.0.

Three words used throughout:

- A **template** is a stored, parameterised query with the question it answers. The
  **registry** is the set of templates.
- The **memory store** is the one Relate file (`.rl`) that holds templates, decisions,
  answers, evidence and plans. The code and the `--ledger` option call it the ledger.
- **Trust** is `high`, `medium` or `low`, computed from the stored evidence each time an
  answer is served (see [Trust](#trust)).

## Quick start (offline, no key)

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Python 3.12 and every
dependency, Relate included (`relate-db` from PyPI), are installed by `uv sync`.

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync                        # a few seconds once the packages are downloaded
uv run shuttle demo setup      # builds data/company.rl and data/finance.sqlite, verified (about 2 s)
uv run shuttle demo run        # the nine-step demo, replayed from a recorded run (about 1 s)
uv run shuttle doctor          # which keys are set (never their values), demo store, recording
```

`demo run` makes no network call and needs no key. It runs the real pipeline on a synthetic
company graph (5,098 nodes) against a new, empty memory store. Every model call is served
from a recording in `data/demo/` (14 decision calls and 4 writer calls, with their original
cost and latency). Each step is compared with the recorded result; a difference, or a call the
recording lacks, is printed and the command exits non-zero. `--json` prints the run as one
JSON object; `--workdir DIR` keeps the memory store so you can look at it.

What the nine steps show:

| Step | What happens |
| --- | --- |
| 1 | A first-time question. No stored query fits, so two independent writers each write one. Their results match, so the answer is served at trust `medium` and the query is stored as a template. |
| 2 | A paraphrase with another value. Served from the stored template: no writer call. Cost and model time are shown beside step 1. |
| 3 | An ambiguous question. The writers read it differently, so both readings come back. The calling agent picks one with `resolve`. Asked again, it is served from the registry at trust `high`. |
| 4 | A question the graph cannot answer. Refused before any writer is paid, with the reason. |
| 5 | A compound question. Split into a plan whose steps are answered from the stored template. Asked again, it makes no model call. |
| 6 | `why` for one answer: its decisions, template, evidence, schema elements and plans, from one path query. |
| 7 | A property is renamed on a copy of the graph. `drift` detects it, infers the rename from sampled values and demotes the template that used it. The earlier question is then refused instead of served stale. |
| 8 | One decision is corrected. A path query finds the two past answers that rested on it, and both are recomputed with no model call. Nothing is deleted. |
| 9 | Totals for first asks against repeats, and a replay of the whole memory store with zero model calls. |

In the recorded run the three first asks took 13 model calls, $0.0122 and 13.6 s of model
time. Asked again, the same three took 2 model calls, $0.00015 and 0.8 s. This is one run of
three question pairs chosen for the demo: an illustration, not a benchmark. Reproduce it with
`uv run shuttle demo run` (step 9 prints the table).

## Explore the memory graph

```sh
uv run shuttle ui --demo
```

This replays the recorded demo into a temporary memory store and opens a read-only explorer
on `http://127.0.0.1:8765`. It shows the memory graph, what each ask cost, why an answer was
given, what a schema element reaches, and what a schema change demoted. It is one static page
served by the Python standard library: no build step, no network, no model call. Ctrl-C
stops it. `--no-open` skips opening a browser.

![The explorer showing why an answer was served from a stored query](docs/explorer.png)

## Use it from an agent (MCP)

`shuttle mcp` serves eleven tools over stdio: `ask`, `ask_compound`, `resolve`, `explain`,
`why`, `correct`, `schema`, `templates`, `impact`, `drift` (a dry run unless told to apply)
and `plan`. The server starts without keys. Without keys, the read-only tools work and the
tools that need a model return a refusal that names the missing variable.

To try it without keys, keep the demo's memory store and point the server at it. For Claude
Code, run this once:

```sh
uv run shuttle demo run --workdir data/demo-run
```

then put this in `.mcp.json` at the repository root:

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/company.rl",
               "--ledger", "data/demo-run/memory.rl"]
    }
  }
}
```

An agent can then call `schema`, `templates`, `plan`, `why` and `impact`, and `ask` any
question the demo already asked (for example "Break down the active Support Tier 1 team by
role."), which is served from the memory store with no model call. With your keys in `.env`,
the same server answers new questions. For a fresh memory store, use
`--ledger data/ledger.rl` (created on first use). Add `--sql data/finance.sqlite` to serve
the SQL store as well (see [More than one store](#more-than-one-store)).

The tool table, what each returns and a generic stdio configuration are in
[docs/mcp.md](docs/mcp.md).

## Run it live with your own keys

```sh
cp .env.example .env           # then fill in the keys
uv run shuttle doctor          # each key should read "set"
uv run shuttle demo run --mode live
```

| What | Provider | Model id | Variable (in `.env` at the repository root) |
| --- | --- | --- | --- |
| Decisions: which template, which parameter values, can the graph answer this, does the result answer the question, which store, how a compound question splits | OpenRouter Decisions API | `google/gemini-decision-1` | `OPENROUTER_API_KEY` |
| Query writers, called only when no stored template answers | Anthropic API | `claude-opus-5-5` and, independently, `claude-haiku-5-5` | `ANTHROPIC_API_KEY` |

shuttle finds `.env` from any working directory. `SHUTTLE_ENV_FILE` points at a file
elsewhere, and `~/.shuttle/.env` also works. Live mode prints the resolved configuration
first. A missing key is one line that names the variable.

Expected cost. A question the registry answers costs one to three decision calls; measured
means were $0.00016 to $0.00061 per question (see [Measured results](#measured-results)). A
first-time question that the writers answer cost about $0.0055 in the demo. The recorded
demo's 18 model calls cost $0.0127 in total. A first live run also pays one prompt-cache write
of about 7,400 tokens per writer model, because the recorded writer calls read the cache. The
cost and duration of a cold live demo run have not been measured yet.

Live output differs from the recording wherever a model answers differently. The step that
expects an ambiguous question fails plainly if the writers happen to agree.

With only `OPENROUTER_API_KEY`, everything that needs no writer works live: the registry path,
refusals, store routing, compound questions over stored templates, and the two-store
measurement script. `uv run shuttle demo record` runs the scenario live and rewrites
`data/demo/`. Its calls go through an on-disk cache outside the repository
(`~/.cache/shuttle-demo`, spend cap $0.50), so recording again is free for calls already made.

## How shuttle uses Relate

Relate is used directly, with no generic graph interface. All Cypher is in
`src/shuttle/graph/`, and every value travels as a parameter.

| Relate feature | Where | What shuttle does with it |
| --- | --- | --- |
| Full-text and vector search fused in one statement | `graph/retrieval.py` (`hybrid_shortlist`) | `SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k)`, `SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k)` and a full-text search over schema elements, combined by reciprocal rank in one query, with the servable filter applied before each `LIMIT` |
| Quantified path patterns | `graph/provenance.py`, `graph/drift.py` | `-[:SUPERSEDES]->+` (correction chains), `<-[:PROPERTY_OF]-{0,1}` (a label reaches its properties' templates), `-[:RECOMPILED_FROM]->+`, `<-[:DEPENDS_ON]-+` (downstream plan steps), `SHORTEST 1` from an answer to a schema element, `{1,4}` for the trail as a subgraph |
| `CALL (x) { ... }` subqueries | `graph/provenance.py`, `graph/drift.py`, `graph/plans.py` | `CALL (e) { ... UNION ... }` joins the two ways an element reaches an answer; `CALL (owner, property) { ... }` samples values per property |
| `COLLECT {}`, `COUNT {}`, `EXISTS {}` | `graph/provenance.py` (`why`), `graph/drift.py`, `graph/ledger.py`, `graph/plans.py` | one row per answer with its decisions, evidence and schema elements; `COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) }`; `WHERE NOT EXISTS { (:Answer)-[:RECOMPILED_FROM]->(a) }` |
| Schema procedures | `graph/schema.py`, `graph/drift.py` | `db.schema.nodeTypeProperties()`, `db.schema.relTypeProperties()`, `db.schema.visualization()`, `db.labels()`, `db.relationshipTypes()`: the schema is read at run time; nothing is hard-coded |
| Dynamic labels and properties | `graph/schema.py`, `graph/values.py`, `graph/drift.py`, `graph/demo_change.py` | `MATCH (x:$($label))`, `x[$property]`, `SET n[$new] = n[$old]`: names read from the graph travel as parameters, never as query text |
| Read-only classification before any generated query runs | `graph/store.py` (`check_read_only`, `run_query`) | `conn.classify(query, params).query_type` must be `"r"`; a write or schema change is refused before it runs |
| Single-file stores | `graph/store.py`, `graph/ledger.py` | the data graph is one `.rl` file opened read-only; the memory store is another |
| Portable dumps | `graph/dumpio.py` (`shuttle store dump` / `load`) | a gzip of JSON lines with index and constraint statements and id-independent content hashes; `demo setup` loads and verifies one |
| One memory graph over several stores | `graph/targets.py`, `graph/plans.py`, `graph/provenance.py` | `(:SchemaElement)-[:IN_TARGET]->(:Target)`, `REFERENCES` for SQL foreign keys, proposed `JOINS_TO` edges between a SQL column and a graph property, `(:Plan)-[:HAS_JOIN]->(:Join)-[:ON_KEY]->(:SchemaElement)`; `impact` and `why` are the same path queries for either store |
| Indexes | `graph/retrieval.py`, `graph/ledger.py` | `CREATE FULLTEXT INDEX ... IF NOT EXISTS`, `CREATE VECTOR INDEX ... OPTIONS {indexConfig: ...}` |

## How it works

The ask path:

```mermaid
flowchart TD
    Q[question from an agent] --> R{registry: does a stored<br/>template answer it?}
    R -- "yes: decision model picks the template<br/>and fills parameters from the graph" --> RUN[check read-only, run]
    R -- no --> G{can the schema<br/>answer it at all?}
    G -- no --> REF[refusal: reason and what is missing]
    G -- yes --> W[two independent writers<br/>each write a query]
    W --> C{same rows?}
    C -- yes --> T[store as template<br/>evidence: agreement] --> RUN
    C -- no --> AMB[ambiguous: both readings returned]
    AMB -- "agent calls resolve" --> T2[store as template<br/>evidence: caller choice] --> RUN
    RUN --> A[answer: rows, reading, trust, query]
```

`ask_compound` first splits a question into sub-questions (one routing decision, one value
decision), stores them as a plan graph, and sends each through the same path. Sub-answers are
stored, explained and reused like any other answer.

What the memory store holds. `why`, `impact`, "what to recompute" and the plan view are each
one path query over it:

```mermaid
flowchart LR
    Question -->|GOT| Answer
    Answer -->|USED| Decision
    Answer -->|FROM_QUERY| Query
    Query -->|INSTANCE_OF| Template
    Template -->|RESTS_ON| Decision
    Template -->|USES| SchemaElement
    Evidence -->|ABOUT| Template
    Decision -->|SUPERSEDES| Decision
    Answer -->|RECOMPILED_FROM| Answer
    Plan -->|PLANS| Question
    Plan -->|HAS_STEP| Step
    Step -->|ANSWERED_BY| Answer
    Step -->|DEPENDS_ON| Step
    SchemaSnapshot -->|HAS| SchemaElement
    SchemaElement -->|PROPERTY_OF| SchemaElement
    SchemaElement -->|RENAMED_TO| SchemaElement
```

### Trust

No person needs to approve anything; a person may. Trust is computed each time a template is
served, from the `Evidence` nodes about it:

- `medium`: two independent writers returned the same rows.
- `high`: the calling agent chose this reading with `resolve`; or a person recorded an
  approval (`shuttle templates approve`); or the writers agreed and the template was then
  reused 3 times, each passing the result check, without a contradiction.
- `low`: nothing confirms it, or a contradiction, correction or schema change is newer than
  the confirmation, or a schema element it uses is gone.

A schema change since the template was written caps it at `medium`. Templates below `medium`
are not served. The full rule, every command and the Python entry points are in
[docs/reference.md](docs/reference.md).

## More than one store

A company's facts live in more than one store. shuttle can answer over a SQLite store as well
as the Relate graph, and Relate stays the single memory and map. The SQL store's schema, the
templates written for it, every answer and every cross-store plan are nodes in the same
memory graph, so one path query says what a schema change in either store reaches.

Offline, no key:

```sh
uv run shuttle demo setup        # also builds data/finance.sqlite (4 tables, 4,919 rows, 0.37 MB)
# map both stores into a memory store and register the gold templates of the SQL demo
uv run shuttle demo seed-stores --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl
# rename a column in a copy of the SQL file, then ask the memory graph what it reaches
cp data/finance.sqlite data/finance-v2.sqlite
uv run shuttle demo rename-column data/finance-v2.sqlite payments.amount amount_usd
uv run shuttle drift --store data/company.rl --sql finance=data/finance-v2.sqlite --ledger data/memory.rl --dry-run
uv run shuttle impact payments.amount --sql data/finance.sqlite --ledger data/memory.rl
```

The `drift` dry run reports the renamed column, infers the rename from sampled values
(overlap 100%) and lists the 6 templates that would be demoted. `impact` is the same single
path query as for a graph property: from the column's `SchemaElement`, through `USES`, to the
stored SQL templates, the answers compiled from them and the plans whose steps used them.
Without `--dry-run`, `drift` demotes those templates so they are no longer served.

With `OPENROUTER_API_KEY` set (decision model only, no writer):

```sh
uv run shuttle ask --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl \
    "What is the lifetime payment total for account CUS-00072?"
uv run shuttle compound --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl \
    "How much has each Enterprise customer paid us in total?"
```

With more than one store, one decision chooses the store. When it says the question needs
several stores, `ask` first tries each store's registry, the most probable store first. If no
stored template answers, `ask` hands the question to the cross-store plan runner, which runs
each step on its store and joins the results on a shared key. Each try is recorded in the
memory store. The second command above is a cross-store plan; its output from a live run (two
decision calls, $0.0005, no writer):

```
compound question, 2 step(s) (routed); complete: yes; trust: high; model calls: 2 decide, 0 generate; cost $0.00046
[1] (company) Which customers are in the Enterprise segment?
    customer_id	customer
    "CUS-00008"	"Nettle Holdings Summit"
[2] (finance) Total amount paid by each customer in a given list of customers (customer_ids: 1 values of column customer_id of step 1)
    customer_id	total_paid	payments
    "CUS-00008"	604891.0	49
join (inner): step 1.customer_id = step 2.customer_id; 1 rows
    customer_id	customer	total_paid	payments
    "CUS-00008"	"Nettle Holdings Summit"	604891.0	49
```

After these two live asks, `impact payments.amount` above also counts their answers and plan.
How targets, read-only SQL, the schema map and cross-store plans work is in
[docs/reference.md](docs/reference.md#more-than-one-store).

## Measured results

Each row is one run on 2026-12-09. Nobody checked answers by hand: scoring compares result
rows with the rows of a gold query on the same store. Definitions, full tables and every
caveat are in [docs/measurements.md](docs/measurements.md). The single-store, SQL and
cross-store question sets are in `data/`; the compound question sets and the public benchmark
graphs are not in this repository.

| What | Result | n | Reproduce | Caveat |
| --- | --- | --- | --- | --- |
| Demo: first asks against repeats | 13 calls, $0.0122, 13.6 s of model time against 2 calls, $0.00015, 0.8 s | 3 question pairs, 1 run | `uv run shuttle demo run` | questions chosen for the demo |
| Registry, company graph, test split | 203 of 292 correct (69.5%), 0 silently wrong, 20 of 20 unanswerable refused, $0.00061 per question | 292 | `scripts/eval.py` | templates are the gold queries of other paraphrases |
| The same, on questions of registered shapes | 92.7% correct | 219 | same | same |
| Cold start with writers (empty registry) | 26 answered by writers, 12 from the registry, 6 ambiguous, 7 refused; exact 21.6%, lenient 47.1%, overlap 68.6%; $0.0045 per question | 51 | `scripts/stream.py` | stopped at 51 of 282 questions (writer account limit); the agreement rule was changed after seeing them |
| Same questions asked again | $0.0005 per question (from $0.0045), median latency 0.6 s (from 4.5 s) | 23 | same | first 23 only |
| Answerability decision | 31 of 32 unanswerable questions refused before a writer is called; about 8 of 451 answerable ones refused wrongly | 483 | same | threshold chosen on the dev split |
| Compound questions | 40 of 40 routed to the gold templates; 85 of 92 gold lookups returned; second pass 0 model calls, $0 | 40 | `scripts/compound_eval.py` | registry seeded with gold queries; writers and proposer off; question files not included |
| Schema drift | 1 rename inferred (overlap 100%), 8 of 73 templates demoted, a high-trust question refused afterwards | 1 store, 1 hand-made change | `uv run shuttle drift` | one change |
| Two stores: SQL-only questions through `ask` | 44 of 45 right, 0 wrong (37 of 45 before the fallback for "several") | 45 | `scripts/sql_eval.py` | the fallback is exercised by 7 questions |
| Two stores: cross-store questions | 20 of 20 right plans and joined rows, through the plan runner and through `ask`; asked again, no model call | 20 | same | 5 question shapes |
| Public graphs (movies, northwind, nba), registry only | 0 to 10% correct | 30 each | `scripts/eval.py` | reuse is rare without recurring questions; graphs not included |

Not measured yet, all waiting on live writer runs (the Anthropic account used here reached
its usage limit); the commands are in [docs/measurements.md](docs/measurements.md#waiting-on-live-writer-runs):

- the cold start on all 282 test questions, the held-out paraphrase pass, and the 51 + 23
  questions again after the accuracy fixes;
- a public graph through the whole loop;
- sub-questions written by the proposer and the writers, and the prose synthesis;
- a query rewritten by the writers after a schema change;
- the demo recorded with schema notes;
- SQL written by the writers;
- the cost and duration of a cold live demo run.

## AI tools used

| Tool | Role |
| --- | --- |
| `google/gemini-decision-1` (OpenRouter Decisions API) | Every runtime decision: template choice, parameter values, answerability, result check, store choice, compound routing. It returns options with probabilities, which are stored. |
| `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API) | The two independent query writers. `claude-haiku-5-5` also writes sub-questions when routing fails, and the optional prose summary of a compound answer. |
| `minishlab/potion-base-8M` via `model2vec` (local, optional: `uv sync --extra embed`) | Embeddings for the hybrid shortlist of large registries. A hashed bag of words stands in without it. |
| Claude Code | Used to write this repository's code, tests and documentation. |

## Limitations

- Two writers agreeing approves a shared reading, not a correct one. Both can make the same
  mistake. The reading is returned with every answer so the caller can check it.
- Paying once is the aim, not a guarantee: in the measured second pass 3 of 23 repeated
  questions still went to the writers and 2 were still ambiguous.
- Reuse depends on questions that recur. On public benchmark questions with no paraphrases the
  registry rarely applies.
- A stored template keeps the reading written for its first question, so a reused answer's
  reading names the original values. The parameters shown are the ones used.
- One `.rl` file admits one open connection, used from the thread that opened it: one process
  per memory store, one call at a time.
- The second store is SQLite only. SQL written by the writers has not been measured live.
- The demo data is synthetic. The evaluation sets are generated paraphrases, not real users'
  questions.
- The decision model is non-deterministic across runs. Every reported number is a single run.

## Licence

Licensed under Apache-2.0, the licence Relate uses; see
[LICENSE](LICENSE). The demo data is synthetic and under the same licence; see
[data/README.md](data/README.md).

More documentation: [docs/reference.md](docs/reference.md) (how a question is answered, every
command, demo data, development), [docs/measurements.md](docs/measurements.md),
[docs/mcp.md](docs/mcp.md), [docs/demo-script.md](docs/demo-script.md) (a two-minute
recording).
