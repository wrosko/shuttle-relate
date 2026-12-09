# shuttle

shuttle is a query tool that a company's AI agents call, over MCP, to ask plain-language
questions of a [Relate](https://relatedb.ai) graph: one call returns rows with the reading and
a trust level, or two readings to choose from, or a refusal that says what is missing. It is
for teams whose agents ask the same kinds of questions again and again and must not be handed
a guessed answer. Every expensive judgment (a written query, a choice between readings, a
correction) is paid for once, kept in one Relate memory store, and reused cheaply.

Three words used throughout: a **template** is a stored, parameterised query with the question
it answers, and the **registry** is the set of them; the **memory store** (called the ledger
in the code and commands) is the one Relate file that holds templates, decisions, answers,
evidence and plans; **trust** is `high`, `medium` or `low`, computed from that evidence each
time an answer is served.

An entry for the Relate by Neo4j Hackathon. Python is managed with
[uv](https://docs.astral.sh/uv/) only.

## Quick start (offline, no key)

```sh
uv sync
uv run shuttle demo setup     # builds data/company.rl from the committed dump and verifies it
uv run shuttle demo run       # the nine-step demo, replayed from a recorded run
```

`demo run` takes about a second, makes no network call and needs no key. It runs the real
pipeline on a synthetic company graph (5,098 nodes) against a new, empty memory store, with
every model call served from a recording in `data/demo/` (33 kB: 16 decision-model calls and
4 writer calls with their original cost and latency). Each step is compared with the recorded
result; a difference, or a call the recording lacks, is printed and the command exits
non-zero. `uv run shuttle doctor` says which keys are present (never their values), whether
the demo store exists and whether the recording is complete.

What the nine steps show:

| Step | What happens |
| --- | --- |
| 1 | A first-time question. No stored query fits, so two independent writers each write one; the results match, so the answer is served at trust `medium` and the query is stored as a template. |
| 2 | A paraphrase with another value. Served from the stored template: no writer call. Cost and model time are printed side by side with step 1. |
| 3 | An ambiguous question. The writers read it differently; both readings come back; the calling agent picks one with `resolve`; asked again, it is served from the registry at trust `high`. |
| 4 | A question the graph cannot answer. Refused before any writer is paid, with the reason. |
| 5 | A compound question. Split into a plan whose steps are answered from the stored template; asked again it makes no model call. |
| 6 | `why` for one answer: its decisions, template, evidence, schema elements and plans, from one path query. |
| 7 | A property is renamed on a copy of the graph. `drift` detects it, infers the rename from sampled values, demotes the template that used it, and the earlier question is refused instead of served stale. |
| 8 | One decision is corrected. A path query finds the two past answers that rested on it; both are recomputed with no model call. Nothing is deleted. |
| 9 | Totals for first asks against repeats, and a replay of the whole memory store with zero model calls. |

In the recorded run the three first asks took 13 model calls, $0.0122 and 13.5 s of model
time; the same three asked again took 4 calls, $0.0003 and 1.2 s (n = 1 run, three question
pairs chosen for the demo: an illustration, not a benchmark; reproduce with
`uv run shuttle demo run`; the whole run is 20 model calls, $0.0129). `--json` prints the run as one JSON object; `--workdir DIR` keeps
the memory store so you can look at it (`uv run shuttle plan list --ledger DIR/memory.rl`).
A shot list for a two-minute recording is in [docs/demo-script.md](docs/demo-script.md).

## Explore the memory graph

```sh
uv run shuttle ui --demo        # or: uv run shuttle ui --ledger DIR/memory.rl --store company.rl
```

This replays the recorded demo into a temporary memory store and opens a read-only explorer
on `http://127.0.0.1:8765`: the memory graph, what each ask cost, why an answer was given,
what a schema element reaches, and what a schema change demoted. It is one static page served
by the Python standard library (no build, no network, no model call).

![The explorer showing why an answer was served from a stored query](docs/explorer.png)

## Run it live with your own keys

```sh
cp .env.example .env          # then fill in the two keys
uv run shuttle doctor         # both keys should read "set"
uv run shuttle demo run --mode live
```

| What | Provider | Model id | Key (in `.env` at the repository root) |
| --- | --- | --- | --- |
| Decisions: which template, which parameter values, can the graph answer this, does the result answer the question, how a compound question splits | OpenRouter Decisions API | `google/gemini-decision-1` | `OPENROUTER_API_KEY` |
| Query writers, called only when no stored template answers | Anthropic API | `claude-opus-5-5` and, independently, `claude-haiku-5-5` | `ANTHROPIC_API_KEY` |

shuttle finds `.env` from any working directory (`SHUTTLE_ENV_FILE` points at a file elsewhere;
`~/.shuttle/.env` also works). Live mode prints the resolved configuration first; missing
keys are one line that names the variables. The recorded run's 20 model calls cost $0.0129 in
total (n = 1; its writer calls read the prompt cache, so a first live run also pays one cache
write of about 7,400 tokens per writer model). Cost and duration of a cold live run:
`TODO(measure)` with `uv run shuttle demo run --mode live`. Live output differs from the
recording wherever a model answers differently; the step that expects an ambiguous question
fails plainly if the writers happen to agree.

`uv run shuttle demo record` runs the scenario live and rewrites `data/demo/`. Calls go
through an on-disk cache outside the repository (`~/.cache/shuttle-demo`, spend cap $0.50), so
recording again is free for calls already made. A step whose model calls fail is written to
the manifest as not recorded, and replay then prints "not recorded yet" for it. The writer
responses in the shipped recording are real `claude-opus-5-5` and `claude-haiku-5-5` outputs
from the measurement run described below, served from its response cache to byte-identical
prompts; see [data/README.md](data/README.md).

## Use it from an agent (MCP)

```sh
uv run shuttle mcp --store data/company.rl --ledger data/ledger.rl
```

serves eleven tools over stdio: `ask`, `ask_compound`, `resolve`, `explain`, `why`, `correct`,
`schema`, `templates`, `impact`, `drift` (a dry run unless told to apply) and `plan`. For
Claude Code, put this in `.mcp.json` at the repository root:

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/company.rl", "--ledger", "data/ledger.rl"]
    }
  }
}
```

Add `--sql data/finance.sqlite` to serve a SQL store as well: `ask`, `ask_compound` and `schema`
then take an optional `target` (a store name); left empty, `ask` lets one decision choose the
store and `ask_compound` plans across both.

The tool table, what the trust levels mean and a generic stdio configuration are in
[docs/mcp.md](docs/mcp.md). The server needs the two keys above (or replay backends and a
ledger that already holds the judgments).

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
decision), stores them as a plan graph, and sends each through the same path, so sub-answers
are stored, explained and reused like any other.

What the memory store holds (one Relate file; `why`, `impact`, "what to recompute" and the plan
view are each one path query over it):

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

Trust is computed each time a template is served, from the `Evidence` nodes about it: `medium`
when two writers agreed, `high` when the caller chose the reading (or after three reuses
that passed the result check, without contradiction), `low` when a contradiction, a correction or a schema change is newer
than the confirmation. Templates below `medium` are not served. Details are under
[How a question is answered](#how-a-question-is-answered).

## How shuttle uses Relate

Relate is used directly; all Cypher is in `src/shuttle/graph/`.

| Relate feature | Where | Construct |
| --- | --- | --- |
| Full-text and vector search fused in one statement | `graph/retrieval.py` (`hybrid_shortlist`) | `SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k) SCORE AS s`, `SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k) SCORE AS s` and a third full-text search over schema elements, combined by reciprocal rank in one query, with the servable filter applied before each `LIMIT` |
| Quantified path patterns | `graph/provenance.py`, `graph/drift.py` | `-[:SUPERSEDES]->+` (correction chains), `<-[:PROPERTY_OF]-{0,1}` (a label reaches its properties' templates), `-[:RECOMPILED_FROM]->+`, `<-[:DEPENDS_ON]-+` (downstream plan steps), `SHORTEST 1` from an answer to a schema element, `{1,4}` for the trail as a subgraph |
| `CALL (x) { ... }` subqueries | `graph/provenance.py` (`impact`, `recompute`), `graph/drift.py`, `graph/plans.py` | `CALL (e) { ... UNION ... }` joins the two ways an element reaches an answer; `CALL (owner, property) { ... }` samples values per property |
| `COLLECT {}`, `COUNT {}`, `EXISTS {}` | `graph/provenance.py` (`why`), `graph/drift.py`, `graph/ledger.py`, `graph/plans.py` | one row per answer with collected decisions, evidence and schema elements; `COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) }`; `WHERE NOT EXISTS { (:Answer)-[:RECOMPILED_FROM]->(a) }` |
| Schema procedures | `graph/schema.py`, `graph/drift.py` | `db.schema.nodeTypeProperties()`, `db.schema.relTypeProperties()`, `db.schema.visualization()`, `db.labels()`, `db.relationshipTypes()`: the schema is read at run time, nothing is hard-coded |
| Dynamic labels and properties | `graph/schema.py`, `graph/values.py`, `graph/drift.py`, `graph/demo_change.py` | `MATCH (x:$($label))`, `x[$property]`, `SET n[$new] = n[$old]`: names read from the graph or given by a caller travel as parameters, never as query text |
| Read-only classification before any generated query runs | `graph/store.py` (`check_read_only`, `run_query`) | `conn.classify(query, params).query_type` must be `"r"`; a write or schema change is refused before execution |
| Single-file stores | `graph/store.py`, `graph/ledger.py` | the data graph is one `.rl` file opened read-only; the memory store (ledger, registry, plans, evidence, schema snapshots) is another |
| Portable dumps | `graph/dumpio.py` (`shuttle store dump` / `load`) | a gzip of JSON lines with index and constraint statements and id-independent content hashes; `demo setup` loads and verifies one |
| One memory graph over several stores | `graph/targets.py`, `graph/plans.py`, `graph/provenance.py` | `(:SchemaElement)-[:IN_TARGET]->(:Target)`, `REFERENCES` for SQL foreign keys, proposed `JOINS_TO` edges between a SQL column and a graph property, `(:Plan)-[:HAS_JOIN]->(:Join)-[:ON_KEY]->(:SchemaElement)`; `impact` and `why` are the same path queries whichever store the element belongs to |
| Indexes | `graph/retrieval.py`, `graph/ledger.py` | `CREATE FULLTEXT INDEX ... IF NOT EXISTS`, `CREATE VECTOR INDEX ... OPTIONS {indexConfig: ...}` |

## AI tools used

| Tool | Role |
| --- | --- |
| `google/gemini-decision-1` (OpenRouter Decisions API) | Every runtime decision: template choice, parameter values, answerability, result check, compound routing. Returns options with probabilities, which are stored. |
| `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API) | The two independent query writers; `claude-haiku-5-5` also writes sub-questions when routing fails and the optional prose summary of a compound answer. |
| `minishlab/potion-base-8M` via `model2vec` (local, optional: `uv sync --extra embed`) | Embeddings for the hybrid shortlist of large registries; a hashed bag of words stands in without it. |
| Claude Code | Used to write this repository's code, tests and documentation. |

## Measured results

Each number below comes from one run; nobody checked answers by hand; the detail, the
definitions and the caveats are in the sections linked.

| What | Result | n | Reproduce | Caveat |
| --- | --- | --- | --- | --- |
| Demo: first asks against repeats | 13 calls, $0.0122, 13.5 s model time against 4 calls, $0.0003, 1.2 s | 3 question pairs, 1 run | `uv run shuttle demo run` | questions chosen for the demo |
| Registry, synthetic company graph, test split | 203 of 292 correct (69.5%), 0 silently wrong, 20 of 20 unanswerable refused, $0.00061 per question | 292 | `scripts/eval.py`, see [Measuring](#measuring) | templates are gold queries of other paraphrases |
| Registry on questions of registered shapes | 92.7% correct | 219 | same | same |
| Cold start with writers (empty registry) | 26 answered by writers, 12 from the registry, 6 ambiguous, 7 refused; exact 21.6%, lenient 47.1%, overlap 68.6%; $0.0045 per question | 51 | `scripts/stream.py`, see [The whole loop](#the-whole-loop-registry-writers-refusal) | the run stopped at 51 of 282 questions; the agreement rule was changed after seeing them |
| Same questions asked again | cost per question $0.0005 (from $0.0045), median latency 0.6 s (from 4.5 s) | 23 | same | first 23 only |
| Answerability decision | 31 of 32 unanswerable questions refused before a writer is called; about 8 of 451 answerable ones refused wrongly | 483 | same | threshold chosen on the dev split |
| Compound questions | 40 of 40 routed to the gold templates; 85 of 92 gold lookups returned; second pass 0 model calls, $0 | 40 | `scripts/compound_eval.py`, see [Compound questions, measured](#compound-questions-measured) | registry seeded with gold queries; writers and proposer off |
| Schema drift | 1 rename inferred (overlap 100%), 8 of 73 templates demoted, a high-trust question refused afterwards | 1 store, 2 changes (a property renamed, a label removed) | `uv run shuttle drift`, same section | one hand-made change |
| Public graphs (movies, northwind, nba), registry only | 0 to 10% correct | 30 each | `scripts/eval.py`, see [Measuring](#measuring) | reuse is rare without recurring questions |

Not measured yet:

- Held-out paraphrases after a cold start with writers: `TODO(measure)` with
  `uv run python scripts/stream.py --store company.rl --questions questions.jsonl --split test
  --cache-dir ~/.cache/shuttle-stream --out-dir ~/shuttle-results/test`.
- The cold-start figures on all 282 questions (only the first 51 ran): `TODO(measure)`, same
  command.
- Sub-questions written by the proposer and writers on compound questions: `TODO(measure)`
  by adding `--proposer --writer --generate-cache ~/.cache/shuttle-eval/compound-generations.jsonl`
  to the `scripts/compound_eval.py` command under
  [Compound questions, measured](#compound-questions-measured).
- A query rewritten by the writers after a schema change: `TODO(measure)` by setting
  `"rewrite": true` under `drift` in `data/demo/script.json` and running
  `uv run shuttle demo record`.
- Cost and duration of a cold live demo run: `TODO(measure)` with
  `uv run shuttle demo run --mode live`.

## Limitations

- Two writers agreeing approves a shared reading, not a correct one. Both can make the same
  mistake; the reading is returned with every answer so the caller can check it, and the
  scores above show how often agreement and the gold query differ.
- Paying once is the aim, not a guarantee: in the measured second pass 3 of 23 repeated
  questions still went to the writers and 2 were still ambiguous.
- Reuse depends on questions that recur. On public benchmark questions with no paraphrases the
  registry rarely applies.
- A stored template keeps the reading written for its first question, so a reused answer's
  reading names the original values (the parameters shown are the ones used).
- One `.rl` file admits one open connection, used from the thread that opened it: one process
  per memory store, one call at a time.
- The second store is SQLite only, and SQL written by the writers has not been measured live
  (see "More than one store").
- The demo data is synthetic; the evaluation sets are generated paraphrases, not real users'
  questions.
- The decision model is non-deterministic across runs; every reported number is a single run.

## Licence

Licensed under Apache-2.0, the licence Relate uses; see
[LICENSE](LICENSE). The demo data is synthetic and under the same licence.

## Developing

```sh
uv sync
uv run shuttle config show     # resolved backends, models and whether each key is set
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Tests use a scripted `FakeProvider` and stores in temporary directories: no network, no key.
An opt-in live check calls each model once or twice (well under one cent):
`SHUTTLE_LIVE=1 uv run pytest tests/test_live.py -s`. Setting both backends to `replay`
(`SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay`) serves recorded decisions
from a ledger store and needs no key. A provider that is out of budget raises a one-line
`QuotaError` naming it; it is never retried in a loop and never recorded as a refusal. After a
change to a prompt, a decision state or `data/demo/script.json`, record the demo again
(`uv run shuttle demo record`): `tests/test_demo_run.py` replays the shipped recording.
Needing a writer (Anthropic) run, not yet measured: the 51 + 23 stream questions after the accuracy fixes (`uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test --sample 51 --phases cold,again --cache-dir ~/.cache/shuttle-stream`; add `--primary claude-haiku-5-5 --second-prompt alternate` for the cheap pair) and the demo with schema notes (set `schema_notes` in `data/demo/script.json`, then `uv run shuttle demo record`).

## Demo data

A synthetic, fictional software company ("Larkspur": customers, tickets, invoices, services,
deployments, incidents) in one connected graph, plus about 480 plain-language questions with
verified gold Cypher. Nothing in it comes from a real source; see [data/README.md](data/README.md)
for provenance and licence and [data/SCHEMA.md](data/SCHEMA.md) for the schema.

```sh
uv run shuttle demo setup                      # data/company.rl from the committed dump; offline, no key
uv run shuttle demo generate --scale small --seed 7 --out data/company.rl --force   # or regenerate
uv run shuttle demo generate --scale medium --dry-run                               # counts only
uv run shuttle demo questions --store data/company.rl --out data/questions.jsonl
uv run shuttle store dump data/company.rl --out data/company-small.jsonl.gz        # portable dump
uv run shuttle store load data/company-small.jsonl.gz --out data/copy.rl [--check|--dry-run|--force]
```

The same seed and scale always give the same graph. A load is verified by node and relationship
counts and id-independent content hashes, and a mismatch leaves the target untouched. Measured
with seed 7 on an Apple-silicon Mac (build is pure Python; load is Relate `UNWIND` batches):

| Scale | Nodes | Relationships | Store size | Generate (build + load) |
| --- | --- | --- | --- | --- |
| tiny (tests) | 626 | 1,130 | 0.6 MB | 0.1 s |
| small | 5,098 | 9,250 | 4.9 MB | 0.4 s |
| medium | 49,912 | 88,310 | 48 MB | 3.2 s |
| large | 292,991 | 503,800 | 102 MB | 19 s |

`demo setup` (load and verify the committed small dump, 0.15 MB) takes about 0.5 s. Questions
(small): 451 answerable over 75 shapes, 32 unanswerable. Reproduce with the commands above; the
tests in `tests/test_demo.py` run in about 5 s.

## How a question is answered

`ask` tries a list of rungs in order and stops at the first one that produces a query that
runs. The order is a setting (`SHUTTLE_ORDER`, or `--order`); the default is
`registry,generator`:

1. **registry**: question -> parameterised query templates, stored as nodes in the ledger
   store. One decision picks a template or "none" from the whole registry (compact schema and
   one line per template in the state; a keyword shortlist only above 150 templates); a match
   below p = 0.90 is not used. One more call fills every parameter from options drawn from
   the graph, the schema or the question. A match below p = 0.97 gets a result check (question,
   query, a few rows) and falls through if it fails.
2. **generator**: the miss path (`src/shuttle/misspath/`). First one decision asks whether the
   schema can answer the question at all; if not, a refusal, and no writer is paid. Otherwise
   two writers each return a query, its parameters and a one-sentence reading of the question.
   Each query must be read-only, name only schema elements that exist, and run within the
   timeout; a writer gets one repair turn after an error or an empty result. If both results
   hold the same rows (columns in any order; one may show extra columns) the answer is served
   and the query is registered as a template, literals turned into parameters. If they differ
   the outcome is `ambiguous`: both readings with a preview of their rows, and the caller picks
   one with `resolve`. A writer is paid once per prompt: asking again reads the ledger.
3. **grammar** (optional, off by default): a decision model picks from schema-derived menus
   and a pure compiler writes the query.

If no rung answers, the result is a refusal with a reason and what is missing. Every decision,
generation, query, outcome and the settings in force are nodes in the ledger; `replay` re-runs
all of it, writers and agreement included, with no model call.

### Approval and trust

Nobody approves anything by hand. Approval is evidence, stored as `Evidence` nodes attached to
a template, and the trust level is computed from it each time the template is served
(`src/shuttle/trust.py`):

| level | rule |
| --- | --- |
| low | no positive evidence stands (none yet, or a contradiction or correction is newer than all of it), or a schema element the template uses is gone |
| medium | two independent writers agreed on the result |
| high | the caller chose this reading with `resolve`, or a named approver recorded an approval, or writer agreement plus 3 reuses since then that passed the result check, without a contradiction; capped at medium if the schema changed since it was written |

Negative evidence: a **contradiction** (two answers from the same template and parameter
values differ) and a **correction** (`correct` on a decision the template came from). Either
demotes the template to low until new positive evidence arrives. The registry serves templates
at or above `SHUTTLE_MIN_TRUST` (default medium). `proposed`/`approved` is derived: approved
means medium or higher. Every answer carries `trust`, `trust_reasons`, `path` (`registry` or
`writer`), `reading` and `reused`. Single-writer mode and `SHUTTLE_ON_DISAGREE=serve_primary`
serve answers at low trust and do not approve them.

```sh
export SHUTTLE_LEDGER=~/shuttle/ledger.rl          # ledger + registry store (or --ledger)
uv run shuttle templates add --store graph.rl --by me --approved-by me --literals \
    --question "Which movies did Keanu Reeves act in?" \
    --cypher "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) RETURN m.title"
uv run shuttle templates list
uv run shuttle templates approve TEMPLATE_ID --by me
uv run shuttle templates impact Person.name --store graph.rl   # what breaks if it is renamed
uv run shuttle ask "What films was Carrie-Anne Moss in?" --store graph.rl [--order registry,grammar] [--json]
uv run shuttle resolve ANSWER_ID 1 --store graph.rl   # choose reading 1 of an ambiguous answer
uv run shuttle mcp --store graph.rl                 # the same tools for an AI agent: docs/mcp.md
uv run shuttle explain ANSWER_ID                    # the query and every decision behind it
uv run shuttle correct DECISION_ID CHOICE --by me --store graph.rl   # supersede + recompile
uv run shuttle replay --store graph.rl              # re-run the ledger: zero model calls
```

`ask`, `resolve`, `correct`, `templates add` and `templates approve` take `--dry-run` (no model
calls, no writes). Any error prints one line. From Python: `shuttle.pipeline.ask(question,
graph, ledger, provider, settings)` returns an `Answer`, a `Refusal` or an `Ambiguous`;
`resolve(answer_id, choice, graph, ledger)`, `explain`, `correct`, `recompile`, `replay`;
templates: `shuttle.registry.register_template`, `register_from_answer`,
`TemplateStore.add_evidence / approve / impact`. `templates approve` remains as an override a
person may use; it is recorded as evidence like everything else.

## Measuring

`scripts/eval.py` runs a questions file (JSON lines: `question`, gold `cypher`, `params`,
`answerable`, optional `shape_id`) against a store and compares result rows with the gold
query's rows on the same store, never query text. It splits by query shape, registers the gold
of one question per registered shape as an approved template, and evaluates the other
questions. Model calls go through an on-disk cache with a hard spend cap.

Measured on 2026-12-09 with `google/gemini-decision-1`, default settings, one run each
(n = questions evaluated; "correct" = rows equal the gold rows; "lenient" also accepts a result
that equals the gold after dropping columns from either side; "silently wrong" = answered but
not correct; latency is median / p95 seconds). The evaluation data is not in this repository.

| questions | order | n | answered | correct | lenient | silently wrong | refused | registry hits | cost / question | latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| company graph, test split | registry | 292 | 199 | 196 (67.1%) | 196 | 3 (1.0%) | 31.8% | 68.2% | $0.00016 | 0.55 / 0.80 |
| company graph, test split | registry,grammar | 292 | 210 | 202 (69.2%) | 206 | 8 (2.7%) | 28.1% | 69.9% | $0.00025 | 0.57 / 1.09 |
| movies (text2cypher) | registry | 30 | 10 | 3 (10.0%) | 6 | 7 (23.3%) | 66.7% | 33.3% | $0.00013 | 0.34 / 0.85 |
| movies (text2cypher) | registry,grammar | 30 | 17 | 6 (20.0%) | 12 | 11 (36.7%) | 43.3% | 33.3% | $0.00023 | 0.73 / 5.33 |
| northwind (text2cypher) | registry | 30 | 2 | 0 | 0 | 2 (6.7%) | 93.3% | 6.7% | $0.00013 | 0.30 / 0.62 |
| northwind (text2cypher) | registry,grammar | 30 | 10 | 3 (10.0%) | 6 | 7 (23.3%) | 66.7% | 6.7% | $0.00039 | 0.65 / 2.56 |
| nba (CypherBench) | registry | 30 | 3 | 2 (6.7%) | 2 | 1 (3.3%) | 90.0% | 10.0% | $0.00015 | 0.28 / 0.57 |
| nba (CypherBench) | registry,grammar | 30 | 13 | 11 (36.7%) | 12 | 2 (6.7%) | 56.7% | 10.0% | $0.00048 | 0.80 / 2.73 |

The table above was measured with the earlier registry defaults ("before" in the
before-and-after table further down, which has the current ones).

How to read it:

- **Company graph** (a synthetic company graph of about 5,000 nodes; 483 questions over 107
  query shapes, 3 to 4 paraphrases each, 32 unanswerable). Shapes were split into dev and test
  before any run; thresholds were left at their defaults after one dev run; the test split
  was run once per order. In the test split 40 shapes had the gold query of one paraphrase
  registered as an approved template, 10 answerable shapes were held out of the registry and
  20 questions are unanswerable. On the 219 questions of registered shapes the registry
  answered 196 correctly (89.5%); all 20 unanswerable questions were refused; the 3 silently
  wrong answers were a template chosen for a question whose own shape was not registered (2)
  or a sibling template (1). Five refusals in the registry-only run were HTTP 429 responses.
- **Public graphs** have no paraphrase sets, so the registry was seeded with the gold queries
  of 40 *other* questions of the same graph, literals turned into parameters, approved
  without review (7 were rejected at registration for naming properties the graph lacks).
  Reuse is rare and, with unreviewed templates and benchmark gold that differs in returned
  columns and limits, often scored wrong: this is the case for evidence before serving. The
  grammar adds coverage on simple schemas and adds silently wrong answers with it, which is
  why it is off by default.
- Nobody checked these answers by hand; scoring is the automatic row comparison only.

```sh
# company graph, test split (repeat with --order registry,grammar)
uv run python scripts/eval.py --store company.rl --questions questions.jsonl --split test \
    --order registry --cache ~/.cache/shuttle-eval/decisions.jsonl --out company-test.jsonl
# a public graph: 30 sampled questions, 40 other gold queries registered
uv run python scripts/eval.py --store movies.rl --questions movies-questions.jsonl \
    --register others:40 --literals --sample 30 --order registry,grammar \
    --cache ~/.cache/shuttle-eval/decisions.jsonl --out movies.jsonl
```

### The whole loop (registry, writers, refusal)

Measured on 2026-12-09, each condition once, nothing checked by hand. **The run is
incomplete**: the Anthropic account reached its usage limit after 51 of the 282 cold-start
questions, so everything below about writers is n = 51 or less, and the held-out paraphrase
pass and the northwind sample did not run. The commands resume from the response caches.

`scripts/stream.py` starts with an empty registry and asks the company test split in a seeded
order (writers `claude-opus-5-5` + `claude-haiku-5-5`, agreement mode), then asks the same
questions again. An ambiguous outcome is resolved by a stand-in caller that always picks the
primary writer's reading. Three scores, strictest first: **exact** (rows equal the gold rows),
**lenient** (equal after dropping columns from one side), **overlap** (same number of rows and
one column in common: the same things were found, shown differently). The gold queries choose
columns and limits the questions do not state, so exact understates and overlap overstates.

| phase | n | registry / writer / ambiguous / refused | exact | lenient | overlap | answered and not overlap, by trust | cost / question | latency median / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cold start, questions 1-51 | 51 (46 answerable) | 12 / 26 / 6 / 7 | 11 (21.6%) | 24 (47.1%) | 35 (68.6%) | medium 2, high 1 | $0.0045 | 4.5 / 7.8 s |
| same questions again, first 23 | 23 (20 answerable) | 13 / 3 / 2 / 5 | 4 | 8 | 14 | medium 2 | $0.0005 | 0.6 / 0.9 s |

Learning curve of the cold phase: questions 1-25, registry hits 8%, $0.0050 per question;
questions 26-50, registry hits 36%, $0.0043. Refusals: all 5 unanswerable questions in the
prefix, and 2 answerable ones (false refusals by the answerability decision). Of the first 51
questions 20 were ambiguous under exact-table agreement; 14 of those differed only in the
columns shown, which is why agreement now accepts that (6 ambiguous, 11.8%). That rule was
chosen after seeing these 51 test questions, so its figures are not held out. Writer token
use: 99.5% of input tokens were cache reads.

The answerability decision alone, on all 483 questions (threshold 0.35, chosen on the dev
split): 31 of the 32 unanswerable questions are refused before any writer is called; about 8 of
451 answerable ones are refused wrongly. The remaining unanswerable question goes to the
writers, whose own refusal was not measured.

Registry matching, before and after the decision-model recipe (company test split, 40 gold
templates registered, registry only, n = 292, one run each):

| defaults | correct | of the 219 questions of registered shapes | silently wrong | refused unanswerable | cost / question |
| --- | --- | --- | --- | --- | --- |
| before (keyword shortlist of 15, accept at p >= 0.5) | 196 (67.1%) | 89.5% | 3 (1.0%) | 20 of 20 | $0.00016 |
| after (every template in the state, accept at p >= 0.90, result check below 0.97) | 203 (69.5%) | 92.7% | 0 | 20 of 20 | $0.00061 |

```sh
# the loop: cold start, second pass, held-out paraphrases, remaining unanswerable questions
uv run python scripts/stream.py --store company.rl --questions questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --out-dir ~/shuttle-results/test
# the same from the caches only (no writer call; stops at the first uncached prompt)
uv run python scripts/stream.py --store company.rl --questions questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --cached-only
# a public graph, 30 questions (its gold is noisy: read exact with care)
uv run python scripts/stream.py --store northwind.rl --questions northwind.jsonl --split all \
    --sample 30 --phases cold --cache-dir ~/.cache/shuttle-stream-northwind
```

`--generator recorded.jsonl` plugs a recorded miss path (`question`, `cypher`, `params` per
line) into the generator rung, so `--order registry,generator` can be measured the same way.

## Compound questions, provenance and drift

Complex questions are built from recurring lookups, so reuse pays most at the sub-question
level. `shuttle compound` (Python: `shuttle.plan.ask_compound`) takes one question and returns
every sub-answer with its path, trust, reading and rows as one machine-readable bundle. It does
not write a prose answer unless `--synthesize` is given: the caller is an agent.

1. **route** (one decision call): is the question compound, and which registered template does
   lookup 1..6 (one `choice` per lookup over the template list, plus "none" and "unlisted").
2. **expand** (one decision call): which grounded values the question gives for each routed
   template's parameters, one yes/no per value, so "compare A and B" becomes the same lookup
   twice. A parameter with no value in the question is filled from an earlier step's rows by
   one more decision (sequential dependencies).
3. Each sub-question, phrased as the template's own question with the values in place, goes
   through `ask` (registry, then writers, then refusal), so it is recorded, explained and
   reused like any other answer.
4. Only when a part has no template or cannot be instantiated does one `generate` call
   (`claude-haiku-5-5`, stable instructions and schema first for prompt caching) write the
   sub-questions, with `{{s1.column}}` placeholders for values an earlier step finds.

The plan is stored in the ledger store as a graph: `(:Plan)-[:PLANS]->(:Question)`,
`(:Plan)-[:HAS_STEP]->(:Step)-[:ANSWERED_BY]->(:Answer)`, `(:Step)-[:DEPENDS_ON]->(:Step)`,
`(:Step)-[:ROUTED_TO]->(:Template)`, `(:Plan)-[:RESTS_ON]->(:Decision)`. A judgment the ledger
already holds for the same state is served from it, so asking a compound question again makes
no model call while the registry is unchanged.

```sh
uv run shuttle compound "Between A and B, who has the larger ARR, and what does each owe?" \
    --store graph.rl [--json] [--synthesize] [--no-proposer] [--dry-run]
uv run shuttle plan show PLAN_ID            # the step DAG: dependencies, reuse, trust
uv run shuttle plan list
uv run shuttle plan replay --store graph.rl # re-derive every plan: zero model calls
uv run shuttle why ANSWER_ID [--json]       # decisions, template, evidence, schema elements, plans
uv run shuttle impact Customer.region --graph NAME   # templates, past answers and plans it reaches
uv run shuttle drift --store graph.rl [--dry-run]    # diff the live schema against the snapshot
```

`why`, `impact`, the "what to recompute after a correction" query and the plan DAG are each
one Cypher statement over the ledger store (`shuttle.graph.provenance`: quantified path
patterns such as `-[:SUPERSEDES]->+` and `<-[:PROPERTY_OF]-{0,1}`, `SHORTEST 1`,
`CALL (x) { ... UNION ... }`, and `COLLECT {}` / `COUNT {}` / `EXISTS {}` subqueries).

`drift` keeps a snapshot of the data graph's schema in the ledger store as `SchemaElement`
nodes (the same nodes templates point at with `USES`), with a description and sampled values
for every property. A later run diffs the live schema against it, proposes renames (a removed
and an added property of one owner whose sampled values overlap by 80% or more), records
"contradiction" evidence by `schema-drift` on every template that uses a removed element (its
trust drops to low and `ask` stops serving it), marks the elements as gone and takes a new
snapshot. `--dry-run` only reads.

For large registries a hybrid shortlist runs before the template decision
(`shuttle.graph.retrieval`): one Cypher statement that fuses a full-text `SEARCH`, a vector
`SEARCH` and a schema-graph source (schema elements matched by name and sample values, then
`USES`) by reciprocal rank, with the servable filter applied before each `LIMIT`. It is used
only above `RetrievalSettings.above` templates (default 150); below that the decision model
sees every template, which measured best. Embeddings are local and optional:
`uv sync --extra embed` installs `model2vec` (`minishlab/potion-base-8M`, 256 dimensions);
without it a deterministic hashed bag-of-words stands in, and the full-text and schema-graph
sources need no embedder at all.

### Compound questions, measured

Measured on 2026-12-09 on the synthetic company graph (about 5,000 nodes) with
`google/gemini-decision-1`, default settings, each condition run once. 40 compound questions
(10 kinds, 2 to 4 gold lookups each, 92 gold lookups, 168 gold key facts) written by a
separate evaluation harness; the registry was seeded with the gold query of one other question
per shape (73 templates; no seed question is in the evaluated sets). The writer and the
proposer were off for this run (no generative model was available), so a part without a
usable template was refused. Thresholds were not tuned on these questions; wiring was checked
on 4 other hand-written questions. Nobody checked answers by hand.

| | pass 1 | pass 2 (same questions again) |
| --- | --- | --- |
| questions | 40 | 40 |
| templates used = gold shapes (exact set) | 40 (100%) | 40 |
| same lookups with the same parameters | 31 (77.5%) | 31 |
| gold lookups whose rows a step returned | 85 of 92 (92.4%) | 85 of 92 |
| steps answered from the registry | 90 of 97 (92.8%) | 90 of 97 |
| every step answered | 34 (85%) | 34 |
| key facts in the bundle as a cell | 128 of 168 (76.2%) | same |
| key facts as a cell, a row count or a column sum | 142 of 168 (84.5%) | same |
| questions with every key fact found | 22 (55%) | 22 |
| decision calls per question | 5.9 | 0 |
| generation calls per question | 0 | 0 |
| cost per question | $0.0030 | $0 |
| latency, median / p95 | 1.98 s / 3.62 s | 0.12 s / 0.18 s |

Pass 2 is served from recorded judgments. The harness's "repeat" set contains 23 of these
questions verbatim; asked afterwards they also made no model call. `plan replay` re-derived
all 103 plans with 0 divergences and 0 model calls. The key facts not found are mostly
comparisons and differences the calling agent is meant to compute from the rows (which entity
is larger, a difference of two totals); the misses in lookups are a value expansion that produced extra lookups (3 questions), a
refused sub-question in the four "generally available features" questions, one date boundary
filled a day off, and two other questions with a refused step. The causes were not analysed
further.

Schema drift on a copy of the same store and ledger: `Customer.region` renamed to `geo` and
every `Repo` node deleted. `drift` reported 1 element added, 9 removed, the rename (overlap
100%), and demoted 8 of 73 templates; a question the registry had answered at high trust
before the change was refused after it; a second `drift` run reported no change.

```sh
uv run python scripts/compound_eval.py --store company.rl --seed-questions questions.jsonl \
    --compound compound.jsonl --exclude-sources single.jsonl repeat.jsonl dev.jsonl --passes 2 \
    --follow repeat.jsonl --cache ~/.cache/shuttle-eval/compound-decisions.jsonl --out out.jsonl
# with a generative model available, also measure the proposer and the writers (cached, capped):
#   ... --proposer --writer --generate-cache ~/.cache/shuttle-eval/compound-generations.jsonl
uv run shuttle drift --store copy/company.rl --ledger copy/ledger.rl   # before and after a change
```

Not measured: the proposer (sub-questions written by the generative model), the writers on
sub-questions with no template, and the prose synthesis. They are covered by tests with a
scripted provider only.

## More than one store: Relate as the map

A company's facts live in more than one store. shuttle can answer over a SQL store as well as
the Relate graph, and Relate stays the single memory and map: the SQL store's schema, the
templates written for it, every answer and every cross-store plan are nodes in the same memory
graph, so one path query says what a schema change in either store reaches.

```sh
uv run shuttle demo setup        # also builds data/finance.sqlite (4 tables, 4,919 rows, 0.37 MB)
# map both stores into the memory graph and register the gold templates of the SQL demo
uv run shuttle demo seed-stores --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl

S="--store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl"
uv run shuttle ask $S "What is the lifetime payment total for account CUS-00072?"
uv run shuttle compound $S "How much has each Enterprise customer paid us in total?"
```

The second command is a cross-store plan. Its output, from a live run (two decision calls,
$0.0005, no writer):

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

### What a schema change reaches, across stores

Rename a column in a copy of the SQL file, then ask the memory graph:

```sh
cp data/finance.sqlite /tmp/finance-v2.sqlite
uv run shuttle demo rename-column /tmp/finance-v2.sqlite payments.amount amount_usd
uv run shuttle drift --store data/company.rl --sql finance=/tmp/finance-v2.sqlite --ledger data/memory.rl --dry-run
uv run shuttle impact payments.amount --sql data/finance.sqlite --ledger data/memory.rl
```

```
== store company (relate)
dry run: no schema change since snapshot 4e89a40e…
== store finance (sqlite)
dry run: schema changed since snapshot ead60ecc…
added:   payments.amount_usd
removed: payments.amount
renamed? payments.amount -> payments.amount_usd (sampled values overlap 100%)
would be demoted: 25ea6fbc…  uses payments.amount  (1 past answers)  Total amount paid by each customer in a given list of customers
would be demoted: fa4f8341…  uses payments.amount  (1 past answers)  How much has customer CUS-00045 paid us in total?
… (6 templates would be demoted)

6 templates, 3 past answers and 1 plans depend on payments.amount (via template)
```

`impact` is the same single path query as for a graph property (`graph/provenance.py`): from
the `SchemaElement` of the column, through `USES` to the stored SQL templates, to the answers
compiled from them and the plans whose steps were routed to them, here a plan whose other step
ran on the Relate graph. Without `--dry-run`, `drift` demotes the six templates (they are no
longer served) exactly as it does for a renamed graph property.

### How it works

- **Targets.** `src/shuttle/targets/` holds a `Target` protocol (`describe`, `check_read_only`,
  `run`, `values`, a `dialect`). The Relate behaviour sits behind it unchanged; `SqliteTarget`
  is the second implementation (standard-library `sqlite3`, no ORM, no query builder). SQL text
  is only in `targets/sqlite.py` (and the demo's gold queries in `targets/demo_sql.py`); Cypher
  stays in `graph/`.
- **Read-only SQL.** The file is opened with `mode=ro`; the session sets `query_only`, turns
  `trusted_schema` off and allows no attached database; an authorizer permits only `SELECT`,
  reads of the main database and functions outside a denylist; before that, the statement is
  tokenised and must be one `SELECT`/`WITH` statement with named parameters only. Values are
  always bound. A list parameter (`IN (:ids)`) is expanded to numbered named parameters. A
  progress handler enforces the statement timeout; results are capped.
- **The schema map.** `shuttle drift --sql` snapshots the SQL schema into the memory graph:
  tables as label elements, columns as property elements, foreign keys as relationship elements
  with `REFERENCES` between their tables, every element tied to its `(:Target)`. Columns whose
  sampled identifiers are all values of one graph property get a proposed `JOINS_TO` edge
  (`payments.customer_id` to `Customer.id`, `payments.invoice_id` to `Invoice.id` in the demo).
  A small SQL reader (`targets/sqlparse.py`) says which tables and columns a template uses;
  when it cannot tell which table a column belongs to it links the table only.
- **Routing.** With more than one store, one decision-model call chooses the store from
  compact schema descriptions, or says the question needs several. Registry candidates are
  then that store's templates only. "Several" and a low-confidence choice are refusals that
  name the next step (`shuttle compound`, or `--target NAME`); nothing is guessed.
- **Writers.** For a SQL store the writers get the SQL dialect rules and the tables in the
  cached part of the prompt and return SQLite SQL with named parameters; agreement compares
  result sets as before. The prompts of the Relate-only path are byte-for-byte unchanged (the
  recorded demo still replays).
- **Cross-store plans.** `shuttle compound --sql ...` routes the parts of a question over the
  stored templates of every store. A step whose template takes a list parameter is fed from
  the column of an earlier step's result that its store holds, and the two results are joined
  in Python on that key (`--join inner|left`). The join is a `(:Join)` node in the plan graph
  with `LEFT`/`RIGHT` steps and `ON_KEY` schema elements; `shuttle why <answer id>` shows it.
  Cross-store plans are assembled from stored templates only: a part with no template is
  reported, not written.

### Measured (two stores, no writer)

One live run with the decision model only (`google/gemini-decision-1`, $0.028 in total) over
the demo's 45 SQL-only questions (12 shapes), 40 graph questions and 20 cross-store questions
(5 shapes), with one gold template seeded per shape. Single run; gold is exact.

| Measure | Result |
| --- | --- |
| Store routing, SQL-only questions | 39 of 45 to the SQL store; 6 sent to "several" (questions about "customers", which the graph also holds) |
| Store routing, graph questions | 38 of 40 to the graph; 2 sent to "several" |
| Store routing, cross-store questions | 20 of 20 to "several" |
| SQL-only questions, registry path, first ask | 37 of 45 right (right template, right parameters, gold rows); 8 refused (6 "several", 2 low confidence); 0 wrong; median 0.70 s, mean $0.00027 |
| The same, asked again | 37 of 45, median 0.29 s |
| Cross-store questions, plan runner, first ask | 20 of 20 right plans and joined rows equal to gold; median 0.65 s, mean $0.00045 |
| The same, asked again | 20 of 20, no model call, median 0.04 s |

```sh
uv run python scripts/sql_eval.py --store data/company.rl --sql data/finance.sqlite \
    --cache ~/.cache/shuttle-sql-eval/decisions.jsonl --out /tmp/sql-eval.jsonl
```

Not measured: the SQL writers. No generative-model budget was available, so SQL written by
the writers, their agreement and the repair turn are covered by tests with a scripted provider
only. With an Anthropic key, the live commands are:

```sh
uv run shuttle ask --store data/company.rl --sql data/finance.sqlite --ledger /tmp/m.rl \
    --target finance "Which payment method brought in the most money in March 2026?"
uv run shuttle resolve <answer id> --ledger /tmp/m.rl --approve   # if the writers disagreed
```

Limits of this part: SQLite only; one join kind per plan and sequential feeds only; a
cross-store plan needs a stored template for every part; join-key proposals come from sampled
value overlap and stay "proposed"; the SQL reader is conservative, so a column in an unusual
construct is linked through its table only.

## Layout

- `src/shuttle/contracts.py`: the frozen dataclasses every layer exchanges.
- `src/shuttle/config.py`, `cli.py`, `errors.py`: settings, the command line, typed errors.
- `src/shuttle/providers/`: the only place model APIs are called (`decide`, `generate`);
  `layered.py` adds recorded-first lookup and the on-disk decision cache.
- `src/shuttle/graph/`: the only place Cypher is written (store access, schema reader, value
  grounding, ledger, template registry store, plans, provenance, drift, retrieval).
- `src/shuttle/registry/`: template parsing, registration, shortlist, matching, slot filling.
- `src/shuttle/misspath/`: the writers (prompt, checks, repair, agreement).
- `src/shuttle/trust.py`, `compare.py`, `present.py`: the trust rule, result comparison, and
  outcomes as JSON.
- `src/shuttle/mcp_server.py`, `docs/mcp.md`: the MCP server and how to connect an agent.
- `src/shuttle/demo/`: the synthetic data generator, `scenario.py` (the nine demo steps) and
  `recording.py` (replay, live, record); `cli_demo.py`: `demo run`, `demo record`, `doctor`.
- `data/demo/`: the demo script and the recorded run.
- `src/shuttle/explorer/`: the visual explorer (`server.py`, pure `views.py`, the one-file
  page `index.html`); its Cypher is in `graph/explore.py`; `cli_ui.py`: `shuttle ui`.
- `src/shuttle/grammar/`: the optional slot grammar (plan, pure compiler, decision rounds).
- `src/shuttle/plan/`: compound questions (decompose, run, replay, scoring); `cli_plans.py`:
  their commands. `src/shuttle/retrieve.py`: the optional hybrid shortlist.
- `src/shuttle/targets/`: the `Target` protocol, the Relate and SQLite targets, the SQL
  reader, the store router and the schema map; `cli_targets.py`: `--sql` and the SQL demo
  commands. `src/shuttle/plan/cross.py`: cross-store plans. `scripts/sql_eval.py`: their
  measurement.
- `src/shuttle/pipeline.py`: `ask`, `resolve`, `explain`, `correct`, `recompile`, `replay`.
- `src/shuttle/evaluation.py`, `scripts/eval.py`, `scripts/stream.py`: measurement.
