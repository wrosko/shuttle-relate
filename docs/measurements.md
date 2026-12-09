# Measurements

Every number here comes from one run on 2026-12-09, unless a section says otherwise. Nobody
checked answers by hand: scoring is an automatic comparison of result rows with the rows of a
gold query on the same store, never of query text. Model calls in the scripts go through an
on-disk cache outside the repository with a hard spend cap, so a re-run with the same cache
costs nothing for calls already made.

What is in the repository and what is not:

- In the repository: the synthetic company graph (as a dump), its 483 single-store questions
  with gold Cypher (`data/questions.jsonl`), the 45 SQL-only and 20 cross-store questions with
  gold (`data/questions-sql.jsonl`, `data/questions-cross.jsonl`) and the demo recording.
- Not in the repository: the 40 compound questions and their companion sets (`compound.jsonl`,
  `single.jsonl`, `repeat.jsonl`, `dev.jsonl`, written by a separate evaluation harness), and
  the public benchmark graphs and questions (movies, northwind, nba). The commands for those
  sections are listed for completeness; they need those files.

Paths below assume `uv run shuttle demo setup` has built `data/company.rl` and
`data/finance.sqlite`.

## Waiting on live writer runs

These need the query writers (Anthropic `claude-opus-5-5` and `claude-haiku-5-5`). The
Anthropic account used for this project reached its usage limit during the cold-start run, so
none of them has run yet:

- `TODO(measure)` Cold start on all 282 test-split questions (only the first 51 ran), the
  held-out paraphrase pass, and the same 51 + 23 questions again after the accuracy fixes:
  `uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test --cache-dir ~/.cache/shuttle-stream --out-dir results/test`
  (add `--sample 51 --phases cold,again` for the 51 + 23 re-run, and
  `--primary claude-haiku-5-5 --second-prompt alternate` for the cheaper pair).
- `TODO(measure)` A public graph through the whole loop (30 northwind questions; the store and
  questions are not in the repository).
- `TODO(measure)` Sub-questions written by the proposer and the writers on compound questions,
  and the prose synthesis: add `--proposer --writer --generate-cache ~/.cache/shuttle-eval/compound-generations.jsonl`
  to the `compound_eval.py` command below.
- `TODO(measure)` A query rewritten by the writers after a schema change: set
  `"rewrite": true` under `drift` in `data/demo/script.json`, then `uv run shuttle demo record`.
- `TODO(measure)` The demo with schema notes: set `"schema_notes": "../company.schema-notes.toml"`
  in `data/demo/script.json`, then `uv run shuttle demo record`.
- `TODO(measure)` SQL written by the writers (their agreement and the repair turn):
  `uv run shuttle ask --store data/company.rl --sql data/finance.sqlite --ledger results/m.rl --target finance "Which payment method brought in the most money in March 2026?"`.
- `TODO(measure)` Cost and duration of a cold live demo run:
  `uv run shuttle demo run --mode live`.

## The demo recording

`uv run shuttle demo run` replays one recorded run (`data/demo/`, recorded 2026-12-09 with
`uv run shuttle demo record --cached-writers`): 14 decision calls and 4 writer calls, $0.0127
in all at the original prices. The three first asks took 13 model calls, $0.0122 and 13.6 s of
model time; asked again, the same three took 2 model calls, $0.00015 and 0.8 s. n = 1 run of
three question pairs chosen for the demo: an illustration, not a benchmark. The writer
responses are real `claude-opus-5-5` and `claude-haiku-5-5` outputs from the cold-start run
below, served from its response cache to byte-identical prompts (see `data/README.md`).

## Registry matching (single store, no writer)

`scripts/eval.py` runs a questions file against a store. It splits questions by query shape
into dev and test before any run, registers the gold query of one question per registered
shape as an approved template, and evaluates the other questions. "Correct" means the rows
equal the gold rows; "lenient" also accepts a result equal to the gold after dropping columns
from either side; "silently wrong" means answered but not correct; latency is median / p95
seconds.

Company graph: about 5,000 nodes; 483 questions over 107 query shapes (75 answerable shapes
with 3 to 4 paraphrases each, and 32 unanswerable questions). Thresholds were left at their
defaults after one dev run; the test split was run once per order. In the test split 40
shapes had one paraphrase's gold registered, 10 answerable shapes were held out of the
registry and 20 questions are unanswerable.

Current defaults against the earlier ones (registry only, test split, n = 292, one run each):

| defaults | correct | on the 219 questions of registered shapes | silently wrong | unanswerable refused | cost / question |
| --- | --- | --- | --- | --- | --- |
| before (keyword shortlist of 15, accept at p >= 0.5) | 196 (67.1%) | 89.5% | 3 (1.0%) | 20 of 20 | $0.00016 |
| after (every template in the state, accept at p >= 0.90, result check below 0.97) | 203 (69.5%) | 92.7% | 0 | 20 of 20 | $0.00061 |

Measured with the earlier defaults only (the "before" row above), with the optional grammar
rung and on public graphs:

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

- With the earlier defaults, the 3 silently wrong answers on the company graph were a
  template chosen for a question whose own shape was not registered (2) or a sibling template
  (1). Five refusals in that registry-only run were HTTP 429 responses.
- Public graphs have no paraphrase sets, so the registry was seeded with the gold queries of
  40 *other* questions of the same graph, literals turned into parameters, approved without
  review (7 were rejected at registration for naming properties the graph lacks). Reuse is
  rare and, with unreviewed templates and benchmark gold that differs in returned columns and
  limits, often scored wrong. The grammar adds coverage on simple schemas and adds silently
  wrong answers with it, which is why it is off by default.

```sh
# company graph, test split (repeat with --order registry,grammar)
uv run python scripts/eval.py --store data/company.rl --questions data/questions.jsonl --split test \
    --order registry --cache ~/.cache/shuttle-eval/decisions.jsonl --out results/company-test.jsonl
# a public graph (store and questions not included): 30 sampled questions, 40 other gold queries
uv run python scripts/eval.py --store movies.rl --questions movies-questions.jsonl \
    --register others:40 --literals --sample 30 --order registry,grammar \
    --cache ~/.cache/shuttle-eval/decisions.jsonl --out results/movies.jsonl
```

`--generator recorded.jsonl` plugs a recorded miss path (`question`, `cypher`, `params` per
line) into the generator rung, so `--order registry,generator` can be measured the same way.

## The whole loop: registry, writers, refusal

**This run is incomplete**: the Anthropic account reached its usage limit after 51 of the 282
cold-start questions, so everything below about writers is n = 51 or less, and the held-out
paraphrase pass and the northwind sample did not run.

`scripts/stream.py` starts with an empty registry and asks the company test split in a seeded
order (writers `claude-opus-5-5` + `claude-haiku-5-5`, agreement mode), then asks the same
questions again. An ambiguous outcome is resolved by a stand-in caller that always picks the
primary writer's reading (a stand-in is not a caller: it approves nothing). Three scores,
strictest first: **exact** (rows equal the gold rows), **lenient** (equal after dropping
columns from one side), **overlap** (same number of rows and one column in common: the same
things were found, shown differently). The gold queries choose columns and limits the
questions do not state, so exact understates and overlap overstates.

| phase | n | registry / writer / ambiguous / refused | exact | lenient | overlap | answered and not overlap, by trust | cost / question | latency median / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cold start, questions 1-51 | 51 (46 answerable) | 12 / 26 / 6 / 7 | 11 (21.6%) | 24 (47.1%) | 35 (68.6%) | medium 2, high 1 | $0.0045 | 4.5 / 7.8 s |
| same questions again, first 23 | 23 (20 answerable) | 13 / 3 / 2 / 5 | 4 | 8 | 14 | medium 2 | $0.0005 | 0.6 / 0.9 s |

Learning curve of the cold phase: questions 1-25, registry hits 8%, $0.0050 per question;
questions 26-50, registry hits 36%, $0.0043. Refusals: all 5 unanswerable questions in the
prefix, and 2 answerable ones (false refusals by the answerability decision). Of the first 51
questions 20 were ambiguous under exact-table agreement; 14 of those differed only in the
columns shown, which is why agreement now accepts that (6 ambiguous, 11.8%). That rule was
chosen after seeing these 51 test questions, so its figures are not held out. In the second
pass 3 of 23 repeated questions still went to the writers and 2 were still ambiguous. Writer
token use: 99.5% of input tokens were cache reads.

The answerability decision alone, on all 483 questions (threshold 0.35, chosen on the dev
split): 31 of the 32 unanswerable questions are refused before any writer is called; about 8
of 451 answerable ones are refused wrongly. The remaining unanswerable question goes to the
writers, whose own refusal was not measured.

```sh
# the loop: cold start, second pass, held-out paraphrases, remaining unanswerable questions
uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --out-dir results/test
# the same from the caches only (no writer call; stops at the first uncached prompt)
uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --cached-only
```

## Compound questions

40 compound questions on the company graph (10 kinds, 2 to 4 gold lookups each, 92 gold
lookups, 168 gold key facts), written by a separate evaluation harness. The registry was
seeded with the gold query of one other question per shape (73 templates; no seed question is
in the evaluated sets). The writer and the proposer were off (no generative model was
available), so a part without a usable template was refused. Thresholds were not tuned on
these questions; wiring was checked on 4 other hand-written questions.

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
is larger, a difference of two totals). The misses in lookups are a value expansion that
produced extra lookups (3 questions), a refused sub-question in the four "generally available
features" questions, one date boundary filled a day off, and two other questions with a
refused step. The causes were not analysed further.

Schema drift on a copy of the same store and ledger: `Customer.region` renamed to `geo` and
every `Repo` node deleted. `drift` reported 1 element added, 9 removed, the rename (overlap
100%), and demoted 8 of 73 templates; a question the registry had answered at high trust
before the change was refused after it; a second `drift` run reported no change. This is one
hand-made change on one store.

```sh
# needs the compound question files, which are not in the repository
uv run python scripts/compound_eval.py --store data/company.rl --seed-questions data/questions.jsonl \
    --compound compound.jsonl --exclude-sources single.jsonl repeat.jsonl dev.jsonl --passes 2 \
    --follow repeat.jsonl --cache ~/.cache/shuttle-eval/compound-decisions.jsonl --out results/compound.jsonl
uv run shuttle drift --store copy/company.rl --ledger copy/ledger.rl   # before and after a change
```

## Two stores (Relate graph + SQLite), decision model only

`scripts/sql_eval.py` maps both stores into a new memory store, seeds one gold template per
shape (21 templates) and measures: store routing (one decision per question), the 45 SQL-only
questions through `ask` with the registry rung only, and the 20 cross-store questions through
the cross-store plan runner, each asked twice. Gold is exact. Model:
`google/gemini-decision-1`. No writer.

```sh
uv run python scripts/sql_eval.py --store data/company.rl --sql data/finance.sqlite \
    --cache ~/.cache/shuttle-sql-eval/decisions.jsonl --out results/sql-eval.jsonl
```

Three runs, each one run of the script:

- **A**: the first run (2026-12-09, $0.028 in total).
- **B**: the code at commit `c4d6d7e` (before the change), with a copy of A's cache; 127 of
  its 285 decision calls were not in that cache, $0.027 of new calls.
- **C**: B's cache, with the change described below ("several" falls back to each store's
  registry, then the plan runner), $0.0097 of new calls. The routing decisions are B's,
  served from the cache, so B and C differ only in what `ask` does after "several".

| Measure | A | B (before the change) | C (after the change) |
| --- | --- | --- | --- |
| Routing, SQL-only questions (n = 45) | 39 to the SQL store, 6 to "several" | 38 to the SQL store, 7 to "several" | same as B |
| Routing, graph questions (n = 40) | 38 to the graph, 2 to "several" | 39 to the graph, 1 to "several" | same as B |
| Routing, cross-store questions (n = 20) | 20 to "several" | 20 to "several" | same as B |
| SQL-only questions, first ask (n = 45) | 37 right; 6 refused "several", 2 low confidence; 0 wrong; median 0.70 s, mean $0.00027 | 37 right; 7 refused "several", 1 low confidence; 0 wrong; median 0.60 s, mean $0.00032 | **44 right** (7 of them after the fallback); 1 refused low confidence; 0 wrong; median 0.85 s, mean $0.00035 |
| The same, asked again (n = 45) | 37 right, median 0.29 s | 37 right, median 0.29 s | 44 right, median 0.29 s |
| Cross-store questions, plan runner, first ask (n = 20) | 20 right; median 0.65 s, mean $0.00045 | 20 right; median 0.68 s, mean $0.00050 | 20 right; median 0.63 s, mean $0.00050 |
| The same, asked again (n = 20) | 20 right, no model call, median 0.04 s | 20 right, no model call | 20 right, no model call |
| Cross-store questions through `ask` (n = 20) | not measured | not measured | 20 handed to the plan runner, 20 right, 0 answered from one store's template; median 1.03 s, mean $0.00061 |

"Right" means the right template, the right parameters and rows equal to gold (SQL-only), or
the right templates and joined rows equal to gold (cross-store). Caveats: the "several" cases
are questions about customers, which both stores hold; the fallback is measured on 7 such
questions only; the store decision is non-deterministic across runs (A and B differ by one
question per set).

Not measured: SQL written by the writers. Their agreement and the repair turn are covered by
tests with a scripted provider only.
