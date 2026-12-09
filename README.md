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
(`google/gemini-decision-1`) makes the decisions; Anthropic (`claude-haiku-5-5`) writes a query
when nothing else can (the miss path, supplied by a separate package). Setting both backends to
`replay` serves recorded decisions from a ledger store and needs no key.

## How a question is answered

`ask` tries a list of rungs in order and stops at the first one that produces a query that
runs. The order is a setting (`SHUTTLE_ORDER`, or `--order`); the default is
`registry,generator`:

1. **registry**: approved question -> parameterised query templates, stored as nodes in the
   ledger store. A local keyword shortlist picks K candidates, one decision picks a template
   or "none of these", one more call fills every parameter from options drawn from the graph
   (stored values), the schema (enumerations) or the question (numbers, dates).
2. **generator**: the miss path, a callable another package supplies. Skipped when absent.
3. **grammar** (optional, off by default): a decision model picks from schema-derived menus
   (start label, relationships, filters, aggregate, order, limit, grounded values) and a pure
   compiler writes the query. It asks first whether the question fits the grammar and
   afterwards whether the compiled query answers it, and refuses otherwise.

If no rung answers, the result is a refusal with a reason and what is missing. Every decision,
query and outcome is a node in the ledger. A template is `proposed` until a person or a named
automatic approver approves it; only approved templates are served.

```sh
export SHUTTLE_LEDGER=~/shuttle/ledger.rl          # ledger + registry store (or --ledger)
uv run shuttle templates add --store graph.rl --by me --approved-by me --literals \
    --question "Which movies did Keanu Reeves act in?" \
    --cypher "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) RETURN m.title"
uv run shuttle templates list
uv run shuttle templates approve TEMPLATE_ID --by me
uv run shuttle templates impact Person.name --store graph.rl   # what breaks if it is renamed
uv run shuttle ask "What films was Carrie-Anne Moss in?" --store graph.rl [--order registry,grammar] [--json]
uv run shuttle explain ANSWER_ID                    # the query and every decision behind it
uv run shuttle correct DECISION_ID CHOICE --by me --store graph.rl   # supersede + recompile
uv run shuttle replay --store graph.rl              # re-run the ledger: zero model calls
```

`ask`, `correct`, `templates add` and `templates approve` take `--dry-run` (no model calls, no
writes). Any error prints one line. From Python: `shuttle.pipeline.ask(question, graph, ledger,
provider, settings, generator=None)`, `explain`, `correct`, `recompile`, `replay`; templates:
`shuttle.registry.register_template`, `register_from_answer`, `TemplateStore.approve / impact`.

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
  columns and limits, often scored wrong: this is the case for approval before serving. The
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

`--generator recorded.jsonl` plugs a recorded miss path (`question`, `cypher`, `params` per
line) into the generator rung, so `--order registry,generator` can be measured the same way.

Layout:

- `src/shuttle/contracts.py`: the frozen dataclasses every layer exchanges.
- `src/shuttle/config.py`, `cli.py`, `errors.py`: settings, the command line, typed errors.
- `src/shuttle/providers/`: the only place model APIs are called (`decide`, `generate`);
  `layered.py` adds recorded-first lookup and the on-disk decision cache.
- `src/shuttle/graph/`: the only place Cypher is written (store access, schema reader, value
  grounding, ledger, template registry store).
- `src/shuttle/registry/`: template parsing, registration, shortlist, matching, slot filling.
- `src/shuttle/grammar/`: the optional slot grammar (plan, pure compiler, decision rounds).
- `src/shuttle/pipeline.py`: `ask`, `explain`, `correct`, `recompile`, `replay`.
- `src/shuttle/evaluation.py`, `scripts/eval.py`: measurement.
