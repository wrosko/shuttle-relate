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
from a recording in `data/demo/` (16 decision calls and 6 writer calls, recorded live with
schema notes on, with their original cost and latency). Each step is compared with the recorded result; a difference, or a call the
recording lacks, is printed and the command exits non-zero. `--json` prints the run as one
JSON object; `--workdir DIR` keeps the memory store so you can look at it.

What the nine steps show:

| Step | What happens |
| --- | --- |
| 1 | A first-time question. No stored query fits, so two independent writers each write one. Their results match, so the answer is served at trust `medium` and the query is stored as a template. |
| 2 | A paraphrase with another value. Served from the stored template: no writer call. Cost and model time are shown beside step 1. |
| 3 | An ambiguous question. The writers read it differently, so both readings come back. The calling agent picks one with `resolve`. Asked again, it is served from the registry at trust `high`. |
| 4 | A question the graph cannot answer. Refused before any writer is paid, with the reason. |
| 5 | A compound question. Split into a plan whose steps are answered from the stored template. Asked again here, it makes no model call because the registry has not changed; in the measured run with writers adding templates, a repeated compound question made about two decision calls. |
| 6 | `why` for one answer: its decisions, template, evidence, schema elements and plans, from one path query. |
| 7 | A property is renamed on a copy of the graph. `drift` detects it, infers the rename from sampled values and demotes the template that used it. The earlier question is then refused instead of served stale; asked with the writers on, they write a new query on the renamed property. |
| 8 | One decision is corrected. A path query finds the two past answers that rested on it, and both are recomputed with no model call. Nothing is deleted. |
| 9 | Totals for first asks against repeats, and a replay of the whole memory store with zero model calls. |

In the recorded run the three first asks took 13 model calls, $0.0135 and 13.6 s of model
time. Asked again, the same three took 3 model calls, $0.00023 and 0.9 s. This is one run of
three question pairs chosen for the demo: an illustration, not a benchmark. Reproduce it with
`uv run shuttle demo run` (step 9 prints the table).

## Explore the memory graph

Live, with your own keys (`OPENROUTER_API_KEY` and `ANTHROPIC_API_KEY` in `.env`):

```sh
uv run shuttle ui --demo --live                       # the demo graph, starting from an empty memory
uv run shuttle ui --store graph.rl --ledger memory.rl # any Relate graph; add --sql for a SQL store
```

The page opens on an ask box with a few questions drawn from the loaded graph's own schema.
Type a question and watch it being worked out: the steps as they happen, the rows, the query,
the time and model cost of that ask, and the new stored query appearing in memory. Ask
something similar and it is answered from memory, with its time and cost beside the first
ask. Asks run one at a time through the same pipeline as `shuttle ask`; the data graph is
opened read-only and only the memory store is written. A session stops asking at a spend cap
(`--spend-cap`, default $1.00), shown on the page.

Offline, with no key:

```sh
uv run shuttle ui --demo
```

This replays the recorded demo into a temporary memory store and opens the same page,
read-only, on a short guided story: a question worked out once, the next one answered from
memory, what happens when a question could mean two things, why an answer was given, what
depends on a field, and what shuttle did when that field was renamed. Every number on the
page is read from the loaded memory store. Each picture has the Cypher statement behind it
one click away, and "Relate names" switches the labels to the graph's own node labels and
relationship types. Without keys the ask box is off and says which variables are missing.

The explorer is one static page served by the Python standard library on `127.0.0.1` only:
no build step, no network, nothing fetched from outside. Ctrl-C stops it. `--no-open` skips
opening a browser; `--dry-run` prints what would be served.

![The explorer's second story step: a similar question answered from memory](docs/explorer.png)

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

A cheaper writer pair is one setting away: `SHUTTLE_WRITERS=cheap` uses `claude-haiku-5-5`
twice, the second call with reworded instructions. Measured on the same 150 cold-start
questions (one run each): $0.0011 against $0.0047 per question, 111 against 119 right, and 26
against 14 answers scored wrong at medium trust, because one model agreeing with itself is
weaker evidence than two models agreeing. The default pair stays the default.

shuttle finds `.env` from any working directory. `SHUTTLE_ENV_FILE` points at a file
elsewhere, and `~/.shuttle/.env` also works. Live mode prints the resolved configuration
first. A missing key is one line that names the variable.

Expected cost. A question the registry answers costs one to three decision calls; measured
means were $0.00016 to $0.00061 per question (see [Measured results](#measured-results)). A
first-time question that the writers answer cost about $0.0055 in the demo, and $0.0080 on
average over the 96 writer-answered questions of the measured cold start. A live demo run from
a fresh clone made 23 model calls and cost $0.0211 in 24 s, with the Anthropic prompt cache
still warm from a recording minutes earlier; cold, the same calls cost $0.0599, most of it one
prompt-cache write per writer model.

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

Each row is one run on 2026-12-09. Scoring compares result rows with the rows of a gold
query on the same store. No person checked answers by hand; 69 answers were checked by one
rater that was itself a model (see the table). The headline scorer ("required columns") asks
that the answer hold the values of the gold columns the question asks for. Definitions, full tables and every
caveat are in [docs/measurements.md](docs/measurements.md). The single-store, SQL and
cross-store question sets are in `data/`; the compound question sets and the public benchmark
graphs are not in this repository.

| What | Result | n | Reproduce | Caveat |
| --- | --- | --- | --- | --- |
| Demo: first asks against repeats | 13 calls, $0.0135, 13.6 s of model time against 3 calls, $0.00023, 0.9 s | 3 question pairs, 1 run | `uv run shuttle demo run` | questions chosen for the demo |
| Live demo from a fresh clone | every step ok, 23 model calls, $0.0211, 24 s | 1 run | `uv run shuttle demo run --mode live` | prompt cache warm; cold, the same calls cost $0.0599 |
| Cold start with writers, empty registry, company test split | 221 of 282 right (78.4%) on the required-columns scorer, 233 (82.6%) if a caller picks the first reading of an ambiguous question; exact 26.6%, overlap 86.5%; 20 of 20 unanswerable refused; $0.0040 per question, median 1.3 s | 282 | `scripts/stream.py` | the rule that two results agree when they differ only in columns shown was set after seeing 51 of these questions |
| Learning curve of that run | registry hits 0% in questions 1-25, 56% in 76-100, 80% in 176-200; cost per question $0.0077 falling to $0.0022 | 282 | same | new shapes keep arriving, so the share drops again at the end |
| Same questions asked again | 226 of 282 right (80.1%); 244 from the registry, 6 to the writers; $0.00031 per question, median 0.02 s | 282 | same | 39 answers scored wrong at medium trust are served again |
| Held-out paraphrases, other values | 37 of 50 (74%) reused a stored template, 32 of those 37 right (86.5%); 12 went to the writers again | 50 | same | generated paraphrases, 3 to 4 per shape |
| Answers scored wrong at medium trust, hand-checked | of 39: 1 wrong, 4 another defensible reading, 28 right but presented differently, 6 scorer or gold artefacts; of 30 scored right: 29 right | 69 | answers from the run above | one rater, itself a model (no person checked) |
| Cheaper writers (`SHUTTLE_WRITERS=cheap`: haiku + haiku, alternate prompt) | 111 of 150 right against 119 for the default pair; $0.0011 against $0.0047 per question; 26 against 14 scored wrong at medium trust | 150 | `scripts/stream.py --sample 150 --primary claude-haiku-5-5 --second claude-haiku-5-5 --second-prompt alternate` | agreement of one model with itself is weaker evidence; one run |
| Schema notes on against off | no measurable effect on a graph with clear names: 80 against 83 right (86 against 85 with the first reading picked); 11 against 7 ambiguous | 100 | `scripts/stream.py --sample 100`, with `SHUTTLE_SCHEMA_NOTES=off` | untested on cryptic names; one run each |
| Registry only, company graph, test split | 203 of 292 correct (69.5%), 0 silently wrong, 20 of 20 unanswerable refused, $0.00061 per question | 292 | `scripts/eval.py` | templates are the gold queries of other paraphrases |
| The same, on questions of registered shapes | 92.7% correct | 219 | same | same |
| Answerability decision | 31 of 32 unanswerable questions refused before a writer is called; about 8 of 451 answerable ones refused wrongly | 483 | same | threshold chosen on the dev split |
| Compound questions, proposer and writers on | 89 of 92 gold lookups returned, 39 of 40 complete, $0.0056 per question; a repeated compound question made about two decision calls (2.15 on average, $0.0020) | 40 | `scripts/compound_eval.py --proposer --writer` | registry seeded with gold queries; templates the writers add change the routing state, so a repeat pays again; question files not included |
| Compound questions, writers off | 40 of 40 routed to the gold templates; 85 of 92 gold lookups returned; repeats made no call only because the registry never changed | 40 | `scripts/compound_eval.py` | registry seeded with gold queries; question files not included |
| Schema drift | 1 rename inferred (overlap 100%), 8 of 73 templates demoted, a high-trust question refused afterwards | 1 store, 1 hand-made change | `uv run shuttle drift` | one change |
| Two stores, SQL-only questions, gold templates seeded | 44 of 45 right, 0 wrong | 45 | `scripts/sql_eval.py` | the fallback for "several" is exercised by 7 questions |
| Two stores, SQL written by the writers, nothing seeded | 37 of 45 right, 3 wrong, 5 unanswered; asked again 38 right, all from the registry | 45 | `scripts/sql_eval.py --writer` | |
| Two stores, cross-store questions, gold templates seeded | 20 of 20 right plans and joined rows | 20 | `scripts/sql_eval.py` | 5 question shapes |
| Two stores, cross-store questions, **nothing seeded** (writers on) | **0 of 20 right** through the plan runner; through `ask`, 5 answered from one store (3 scored right), 15 unanswered | 20 | `scripts/sql_eval.py --writer` | cause: the plan runner only uses stored templates and does not ask the writers for a missing step; the SQL questions register finance templates only, so no graph-side step exists |
| Public graph (northwind), whole loop | 12 of 30 exactly right, 25 by the writers; asked again, same accuracy at $0.00004 per question | 30 | `scripts/stream.py` | exact scorer only; graph not included |
| Public graphs (movies, northwind, nba), registry only | 0 to 10% correct | 30 each | `scripts/eval.py` | reuse is rare without recurring questions; graphs not included |

Not measured: the prose synthesis of a compound answer, and questions from real users.

**Interim, partial: a head-to-head with an agent in the loop.** A separate head-to-head
harness (an agent driven by `claude-haiku-5-5`, the small company graph, one run, still in
progress) currently shows the baseline agent writing its own Cypher at **88.6% strict
(n = 70) and $0.0017 per question**, against an agent using shuttle from an empty memory at
**81.4% (n = 70) and $0.0154 per question**. On this comparison shuttle is so far less
accurate and about nine times as expensive per question. These figures are not final and will
be replaced when that run completes; the harness is not in this repository.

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
- Paying once is the aim, not a guarantee: asked a second time, 6 of 282 questions still went
  to the writers and 11 were still ambiguous; with the proposer and writers on, a repeated
  compound question still makes new decision calls.
- An approved wrong answer is served again. In the cold start 39 answers were scored wrong at
  medium trust (a model's hand-check found 1 of them truly wrong and most of the rest right
  but shown differently); all were served again at medium. Trust `medium` means two writers
  agreed, nothing more.
- Cross-store questions need a stored template on each side. The plan runner does not ask the
  writers for a missing step, so with nothing seeded 0 of 20 cross-store questions were
  answered right (20 of 20 with gold templates seeded).
- Schema notes had no measurable effect on the demo graph, whose names are already clear; they
  are untested on a graph with cryptic names.
- Reuse depends on questions that recur. On public benchmark questions with no paraphrases the
  registry rarely applies.
- A stored template keeps the reading written for its first question, so a reused answer's
  reading names the original values. The parameters shown are the ones used.
- One `.rl` file admits one open connection, used from the thread that opened it: one process
  per memory store, one call at a time.
- The second store is SQLite only.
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
