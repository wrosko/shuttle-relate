# shuttle

A graph query tool for agents, built on [Relate](https://relatedb.ai). An agent asks a
plain-language question of a Relate graph and gets an answer, or a clear refusal, in one call.
Each judgment made along the way is stored in the graph and reused.

Work in progress for the Relate by Neo4j Hackathon. Setup, run modes (live with your own API
keys, or replay with none) and measured results will be documented here as they land.

Python is managed with [uv](https://docs.astral.sh/uv/) only.

## Developing

```sh
uv sync
uv run shuttle config show     # resolved backends, models and whether each key is set
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Tests use a scripted `FakeProvider` and stores in temporary directories: no network, no key.
An opt-in live check calls each model once or twice (well under one cent):
`SHUTTLE_LIVE=1 uv run pytest tests/test_live.py -s`.

Keys go in `.env` (copy `.env.example`). OpenRouter's Decisions API
(`google/gemini-decision-1`) makes the decisions (template choice, parameter values,
answerability, result checks). Anthropic writes a query when no stored template answers a
question: `claude-opus-5-5` and, independently, `claude-haiku-5-5` (both settings). Setting
both backends to `replay` serves recorded decisions from a ledger store and needs no key. A
provider that is out of budget (usage limit, no credit) raises a one-line `QuotaError` naming
it; it is never retried in a loop and never recorded as a refusal.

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
| high | the caller chose this reading with `resolve`, or a named approver recorded an approval, or writer agreement plus 3 reuses since then without a contradiction; capped at medium if the schema changed since it was written |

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

Layout:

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
- `src/shuttle/grammar/`: the optional slot grammar (plan, pure compiler, decision rounds).
- `src/shuttle/plan/`: compound questions (decompose, run, replay, scoring); `cli_plans.py`:
  their commands. `src/shuttle/retrieve.py`: the optional hybrid shortlist.
- `src/shuttle/pipeline.py`: `ask`, `resolve`, `explain`, `correct`, `recompile`, `replay`.
- `src/shuttle/evaluation.py`, `scripts/eval.py`, `scripts/stream.py`: measurement.
