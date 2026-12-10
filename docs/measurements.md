# Measurements

Every number here comes from one run on 2026-12-09, unless a section says otherwise. Scoring
is an automatic comparison of result rows with the rows of a gold query on the same store,
never of query text. No person checked answers by hand. One hand-check pass (69 answers of the
live cold start, below) was done by a single rater that was itself a model (Claude Sonnet,
given the question, the gold query and rows, and the served query, reading and rows); treat
it as a second opinion on the scorer, not as human review. Model calls in the scripts go
through an on-disk cache outside the repository with a hard spend cap, so a re-run with the
same cache costs nothing for calls already made.

What is in the repository and what is not:

- In the repository: the synthetic company graph (as a dump), its 483 single-store questions
  with gold Cypher (`data/questions.jsonl`), the 45 SQL-only and 20 cross-store questions with
  gold (`data/questions-sql.jsonl`, `data/questions-cross.jsonl`) and the demo recording.
- Also in the repository: the agent benchmark (`bench/`, its own uv project; commands, costs
  and caveats in [bench/README.md](../bench/README.md)). It holds the agent loop and its tool
  arms, the scorer, the consistency metric, the 40 compound questions and their companion sets
  (`bench/sets/`: `single`, `single2`, `compound`, `repeat`, `consistency`, `sonnet40`,
  `sonnet40p`, `dev`, all with gold), and summary tables of every agent run
  (`bench/summary/`).
- Not in the repository: the public benchmark graphs and questions (movies, northwind, nba).
  The commands for those sections are listed for completeness; they need those files.

Paths below assume `uv run shuttle demo setup` has built `data/company.rl` and
`data/finance.sqlite`.

## The headline figures

This section was the README's Results section. A `claude-haiku-5-5` agent on a synthetic
company graph (5,098 nodes). Answers are scored by comparing rows with a reference query's
rows. Measured 2026-12-09, before the 2026-12-10 behaviour change described under the next
heading; not rerun.

| What was measured | n | Result |
| --- | --- | --- |
| Against Relate's stock MCP server, first asks | 70 | stock server 54 right, shuttle 59 to 61. The cause is one rare relationship missing from the stock server's sampled schema. |
| Against a well-built plain agent (full schema, its own queries): first asks, then later asks in other words | 70, 68 | plain 62 and 58; shuttle 59 to 61 and 56 to 61 in six repetitions. Level within a few questions: 1 to 3 below on first asks, 2 below to 3 above on later asks. 28 to 43% of later asks came from memory. |
| Badly named schema (terse names, coded values) | 100 | plain agent 60 right, shuttle with field meanings drafted once ($0.37) 77, asked again 80. shuttle ran with its writer models, at $0.0094 per question against $0.0017. |
| One question in five wordings, 16 kinds of question | 80 | shuttle 70 right, one answer for all five wordings in 11 of 16 kinds; plain agent 61 to 63 right, 9 or 10 kinds. shuttle ran with its writer models, at about five times the cost. |

**Real public data.** On real public data with real cryptic names (one year of the NTSB
aviation accident database, 18,579 nodes, columns such as `ev_highest_injury`, `far_part` and
`inj_person_category`), a plain Haiku agent with the full schema already got 29 to 30 of 30
first asks right. shuttle could not beat it on accuracy, and it cost more per first ask:
$0.0017 for teach mode and $0.0031 with drafted meanings, against $0.0012. Asking the same
questions again from memory was the fastest condition (4.9 s median). The meanings `shuttle
describe` drafted matched the NTSB's official data dictionary on 57 of 60 sampled fields
(model-judged). Details: [real-data.md](real-data.md).

shuttle does not make a good agent smarter on a clean schema, and it did not cost less there
($0.0016 to $0.0034 per question against $0.0016 to $0.0017). It makes what agents learn
shared, explainable, consistent and correctable, and it helped where the schema was hard to
read.

**What goes wrong.** Memory repeats a mistake as faithfully as a success, until someone or
something notices. That is why recall and blind-spot notes exist. In the recorded memory, 7
wrong answers were served from memory; notes flagged the stored query behind 4 of them and
missed the other 3. Of the 7 stored queries with a note, 3 had answers scored right, so a
note is a prompt to look, not a verdict. A correction puts another agent's reading in place;
it is not ground truth. Only 28 to 43% of reworded questions were answered from memory. All of
this is one synthetic company plus one public dataset; no real users' questions were tested,
and most rows are a single run.

### What we learned

- **Agents reword questions, and that defeats a cache.** With our first tool description the
  agent reworded all but 7 of 115 questions. Telling it to pass them verbatim fixed reuse.
- **A shared memory spreads a mistake, and also makes it findable.** A plain agent makes the
  same mistake one answer at a time, where nobody can list them. Here it is one node with
  every answer that used it a short path away.
- **A sampled schema can hide a rare relationship.** At the sample size our agent chose,
  Relate's stock `get_schema` left out a relationship type that 74 of 515 tickets have.
  shuttle reads the schema whole once and keeps it in the memory graph.

## Every measurement in one table

One row per measurement; the sections below give the detail. Each row is one run.

Measured before 2026-12-10, when a stored query's values not stated in its own question (a
state code, a weather code, a row limit) stopped being served as constants and became a
choice for the decision model, and a failed result check of a reuse stopped demoting the
stored query: the registry, teach-mode, NTSB and agent-benchmark figures below (accuracy,
reuse, decisions and cost per question) predate that change and were not rerun.

| What | Result | n | Reproduce | Caveat |
| --- | --- | --- | --- | --- |
| Demo: first asks against repeats | 13 calls, $0.01315, 13.2 s of model time against 3 calls, $0.00023, 1.0 s | 3 question pairs, 1 run | `uv run shuttle demo run` | questions chosen for the demo |
| Live demo from a fresh clone | every step ok, 28 model calls, $0.1012, 28 s | 1 run | `uv run shuttle demo run --mode live` | prompt cache cold: most of the cost is cache writes |
| Template shortlist with a real embedder | recall@15 of the one-statement hybrid 94 to 98% (potion-base-8M or EmbeddingGemma 2) against 88 to 90% (hashed) at 150 to 448 templates; end to end the two-stage match (shortlist 15, then every template on an uncertain choice or "none") got 94 right against 95 for every template at 60 templates ($0.00078 against $0.00104) and 92 against 83 at 150 ($0.00116 against $0.00203), none silently wrong | 174 queries offline; 120 questions end to end, a second run identical | `scripts/retrieval_eval.py`, `scripts/eval.py --fallback all --fallback-on-none yes [--pad-to 150]` | padded with schema-derived distractors; synthetic data; the "none" rule was chosen on the 60-template rows |
| Cold start with writers, empty registry, company test split | 221 of 282 right (78.4%) on the required-columns scorer, 233 (82.6%) if a caller picks the first reading of an ambiguous question; exact 26.6%, overlap 86.5%; 20 of 20 unanswerable refused; $0.0040 per question, median 1.3 s | 282 | `scripts/stream.py` | the rule that two results agree when they differ only in columns shown was set after seeing 51 of these questions |
| Learning curve of that run | registry hits 0% in questions 1-25, 56% in 76-100, 80% in 176-200; cost per question $0.0077 falling to $0.0022 | 282 | same | new shapes keep arriving, so the share drops again at the end |
| Same questions asked again | 226 of 282 right (80.1%); 244 from the registry, 6 to the writers; $0.00031 per question, median 0.02 s | 282 | same | 39 answers scored wrong at medium trust are served again |
| Held-out paraphrases, other values | 37 of 50 (74%) reused a stored template, 32 of those 37 right (86.5%); 12 went to the writers again | 50 | same | generated paraphrases, 3 to 4 per shape |
| Answers scored wrong at medium trust, hand-checked | of 39: 1 wrong, 4 another defensible reading, 28 right but presented differently, 6 scorer or gold artefacts; of 30 scored right: 29 right | 69 | answers from the run above | one rater, itself a model (no person checked) |
| Cheaper writers (`SHUTTLE_WRITERS=cheap`: haiku + haiku, alternate prompt) | 111 of 150 right against 119 for the default pair; $0.0011 against $0.0047 per question; 26 against 14 scored wrong at medium trust | 150 | `scripts/stream.py --sample 150 --primary claude-haiku-5-5 --second claude-haiku-5-5 --second-prompt alternate` | agreement of one model with itself is weaker evidence; one run |
| Schema notes on against off | no measurable effect on a graph with clear names: 80 against 83 right (86 against 85 with the first reading picked); 11 against 7 ambiguous | 100 | `scripts/stream.py --sample 100`, with `SHUTTLE_SCHEMA_NOTES=off` | clear names; one run each |
| Badly named schema (cryptic twin): drafted field meanings | 77 of 100 right with drafted meanings against 63 without and 60 for a tool-loop agent writing its own Cypher; asked again 80 against 68; held-out paraphrases 36 of 43 against 26 of 43; drafting cost $0.37 once | 100 (43 paraphrases) | `shuttle demo cryptic`, `shuttle describe`, `scripts/stream.py --sample 100` | synthetic twin; one run each; baseline agent built for this test |
| Drafted meanings against the hidden mapping | 200 of 225 right, 19 partly, 6 wrong; 137 of 141 high-confidence ones right, 0 wrong | 225 | `shuttle describe` on the twin | graded by a model with a written rubric, no person |
| Agent in the loop, first asks, empty memory: plain agent / shuttle `writers` / shuttle `teach` | 62 / 61 / 63 of 70 right; $0.0017 / $0.0102 / $0.0018 per question; median 7.8 / 10.2 / 7.9 s; re-run with `bench/`: plain 62, teach 59 of 70 at $0.0016 / $0.0020; teach in three repetitions with `bench/`: 59, 61, 61 of 70 | 70 | `bench/`: `uv run python -m agent_bench run --arm plain` / `--arm shuttle --mode writers` / `--arm shuttle --mode teach`, `--set single` | haiku agent; one run each; plain and writers rows are the harness's recorded runs; teach re-run with `bench/` in [The agent benchmark](#the-agent-benchmark) |
| Agent in the loop, later asks of the same kinds: plain / `writers` / `teach` | 58 / 59 / 61 of 68 right; $0.0017 / $0.0075 / $0.0015; 7.8 / 8.2 / 6.6 s; from memory 41% (`writers`), 35% (`teach`); teach re-run with `bench/`: 56 of 68 at $0.0016, 40% from memory; teach in three repetitions with `bench/`: 56, 60, 59 of 68, 28 to 40% from memory | 68 | same | answers from memory cost $0.0011 and 5 s; the rest cost a first ask; 2 memory-served answers scored wrong in teach, 3 in writers |
| Agent in the loop, the same 70 questions again, `teach` | 62 of 70 right; $0.0011 per question, median 4.7 s; 40 (57%) from memory at $0.0006 and 3.9 s each | 70 | same | 4 of the 40 memory-served answers scored wrong: taught queries that were wrong the first time, served again |
| A second, differently prompted agent on the memory the first one taught | 25 of 70 answered from memory, 24 right, $0.0009 each; 60 of 70 right overall | 70 | same | its rewording of questions cost accuracy on the ones it wrote itself (36 of 45) |
| Registry only, company graph, test split | 203 of 292 correct (69.5%), 0 silently wrong, 20 of 20 unanswerable refused, $0.00061 per question | 292 | `scripts/eval.py` | templates are the gold queries of other paraphrases |
| The same, on questions of registered shapes | 92.7% correct | 219 | same | same |
| Answerability decision | 31 of 32 unanswerable questions refused before a writer is called; about 8 of 451 answerable ones refused wrongly | 483 | same | threshold chosen on the dev split |
| Compound questions, proposer and writers on | 89 of 92 gold lookups returned, 39 of 40 complete, $0.0056 per question; a repeated compound question made about two decision calls (2.15 on average, $0.0020) | 40 | `scripts/compound_eval.py --proposer --writer --compound bench/sets/compound.jsonl` | registry seeded with gold queries; templates the writers add change the routing state, so a repeat pays again |
| Compound questions, writers off | 40 of 40 routed to the gold templates; 85 of 92 gold lookups returned; repeats made no call only because the registry never changed | 40 | `scripts/compound_eval.py --compound bench/sets/compound.jsonl` | registry seeded with gold queries |
| Schema drift | 1 rename inferred (overlap 100%), 8 of 73 templates demoted, a high-trust question refused afterwards | 1 store, 1 hand-made change | `uv run shuttle drift` | one change |
| Two stores, SQL-only questions, gold templates seeded | 44 of 45 right, 0 wrong | 45 | `scripts/sql_eval.py` | the fallback for "several" is exercised by 7 questions |
| Two stores, SQL written by the writers, nothing seeded | 37 of 45 right, 3 wrong, 5 unanswered; asked again 38 right, all from the registry | 45 | `scripts/sql_eval.py --writer` | |
| Two stores, cross-store questions, gold templates seeded | 20 of 20 right plans and joined rows | 20 | `scripts/sql_eval.py` | 5 question shapes |
| Two stores, cross-store questions, **nothing seeded** (writers on) | **13 of 20 exactly right** asked cold and 13 of 20 asked again (before: 0 of 20); all 20 planned, written, joined and registered; cold mean $0.0077 per question (58 decision calls, 20 questions), asked again mean $0.0010 | 20 | `scripts/sql_eval.py --writer` | the 7 not right are the NPS shapes: the writers average without `round(..., 2)`, the gold rounds (checked in two writer queries from the cache, not row by row); one run |
| Real public data (NTSB aviation accidents, 2022; real cryptic names), agent in the loop: plain / teach / teach with drafted meanings / asked again | first asks 29 / 30 / 29 / 29 of 30 strict (30 / 30 / 30 / 30 by hand); rewordings 10 / 8 / 9 / 9 of 10 (all 10 by hand); $0.0012 / $0.0017 / $0.0031 / $0.0016 per first ask; 21 of 40 from memory when asked again | 40 | `bench/`, sets `ntsb` and `ntsb2`; [real-data.md](real-data.md) | the plain agent is at the ceiling here; one run each, a second of plain and of meanings; hand check by a model |
| Drafted meanings against the NTSB data dictionary | 57 right, 2 partly, 1 wrong | 60 sampled fields | `shuttle describe` on the NTSB graph | judged by a model against the official dictionary |
| Public graph (northwind), whole loop | 12 of 30 exactly right, 25 by the writers; asked again, same accuracy at $0.00004 per question | 30 | `scripts/stream.py` | exact scorer only; graph not included |
| Public graphs (movies, northwind, nba), registry only | 0 to 10% correct | 30 each | `scripts/eval.py` | reuse is rare without recurring questions; graphs not included |

Not measured: the prose synthesis of a compound answer, and questions from real users.

## The demo recording and a live run

`uv run shuttle demo run` replays one recorded run (`data/demo/`, recorded 2026-12-09 with
`uv run shuttle demo record`: live writers, schema notes on, and the writers' rewrite after
the schema change on): 28 model calls, 6 of them writer calls, $0.0607 in all at the original
prices, prompt-cache writes included. The three first asks took 13 model calls, $0.01315 and
13.2 s of model time; asked again, the same three took 3 model calls, $0.00023 and 1.0 s.
In the teach step the agent's query is scripted: teaching it took 3 decision calls
($0.00037, 1.4 s) and no writer call, and the reworded question after it was answered from
memory with 2 decision calls ($0.00023, 0.7 s). After the rename in step 8 the writers wrote
a new query on the renamed property (2 decision and 2 writer calls, $0.046, most of it one
prompt-cache write for the changed schema). n = 1 run of question pairs chosen for the demo:
an illustration, not a benchmark.

The ambiguous question is "How many email tickets are still waiting on us?". Its two
readings differ in meaning and in result: tickets that are open or pending (5) against open
only (1). It came back ambiguous in 3 of 3 live probes before recording; five other
candidate questions were dropped because the writers agreed or refused. Whether a question
comes back ambiguous is not stable from one call to the next, so the live demo's step 3 can
fail.

Live mode from a fresh clone (`git clone`, `uv sync`, `uv run shuttle demo setup`, keys in
`.env`, `uv run shuttle demo run --mode live`), 2026-12-09, n = 1: every step ok, 28 model
calls, $0.1012 by the run's own count, 28 s wall clock. Most of that cost is prompt-cache
writes: one per writer model for the schema, and again after the rename in step 8 changes
the schema. With the cache warm from a run minutes earlier, an earlier nine-step version of
the demo cost $0.0211 for 23 calls.

```sh
uv run shuttle demo record            # live, both keys; calls cached in ~/.cache/shuttle-demo
uv run shuttle demo run --mode live   # live, uncached; prints what it spent at the end
```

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

`scripts/stream.py` starts with an empty memory store and asks the company test split in a
seeded order (seed 7), then asks the same questions again, then held-out paraphrases, then the
unanswerable questions of the other split. Writers: `claude-opus-5-5` + `claude-haiku-5-5`,
agreement mode, same prompt (the default pair); decisions: `google/gemini-decision-1`; schema
notes on (`data/company.schema-notes.toml`, picked up beside `data/company.rl`). One run,
2026-12-09, all 282 cold-start questions (the earlier run stopped at 51 on the writer account
limit; it is superseded by this one).

An ambiguous outcome is counted three ways: **unresolved** (not an answer: wrong), **stand-in**
(a stand-in caller always picks the primary writer's reading; a stand-in approves nothing) and
**oracle** (right if either reading is right). Scorers, strictest first: **exact** (rows equal
the gold rows), **lenient** (equal after dropping columns from one side), **required** (the
headline: the answer holds the values of the gold columns the question asks for, extra columns
allowed; per-shape lists in `data/questions.required.json`), **overlap** (same number of rows
and one column in common). A refused unanswerable question counts as right everywhere.

| phase | n | registry / writers / ambiguous / refused | required: unresolved / stand-in / oracle | exact | lenient | overlap | cost / question: mean, median, p95 | latency median / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cold start | 282 (262 answerable) | 146 / 96 / 19 / 21 | **221 (78.4%)** / 233 (82.6%) / 235 (83.3%) | 75 / 79 / 79 | 181 / 188 / 190 | 244 / 259 / 261 | $0.0040, $0.0012, $0.0099 | 1.28 / 8.81 s |
| same questions again | 282 | 244 / 6 / 11 / 21 | **226 (80.1%)** / 234 (83.0%) / 236 (83.7%) | 79 / 81 / 81 | 190 / 195 / 197 | 252 / 260 / 262 | $0.00031, $0, $0.0016 | 0.02 / 0.94 s |
| held-out paraphrases | 50 (all answerable) | 37 / 12 / 1 / 0 | **43 (86.0%)** / 44 / 44 | 13 | 31 | 47 / 48 / 48 | $0.0034, $0.0016, $0.0103 | 1.04 / 7.55 s |
| unanswerable, other split | 12 | 0 / 0 / 0 / 12 | 12 of 12 refused | | | | $0.0031 mean | 0.82 / 6.30 s |

By path, cold start (required scorer): registry 124 of 146 right (84.9%, mean $0.0010, median
0.83 s); writers 77 of 96 (80.2%, mean $0.0080, median 5.4 s); ambiguous 19 (the stand-in's
pick right in 12, either reading right in 14); refused 21: all 20 unanswerable questions of
the split, and 1 answerable question refused wrongly. Same questions again: registry 202 of
244, writers 4 of 6, ambiguous 11 (an ambiguous question stays ambiguous until a real caller
resolves it; the stand-in does not approve).

By trust (answered questions, required scorer): cold start, medium 200 right and 39 wrong of
239, low 1 of 3, high none (high needs a caller's choice, a person's approval, or three
checked reuses). Asked again: high 7 of 7 right, medium 199 right and 43 wrong of 242, low 0
of 1. All 39 cold-start answers scored wrong at medium trust were served again, still at
medium: a wrong approved template keeps being served until something contradicts it. The 4
more on the second pass were questions served from a template approved later in the stream
(Q0005, answered right by the writers in the cold start; Q0083, Q0243 and Q0246, ambiguous in
the cold start).

Learning curve of the cold start (registry hits by position in the stream, 25 questions per
bin): 0%, 28%, 44%, 56%, 60%, 56%, 60%, 80%, 76%, 68%, 48%, 29% (last 7). Cost per question
fell from $0.0077 in the first 25 to $0.0022 to $0.0026 in questions 176-250, and rose again
at the end, where shapes not seen before appear. Writer token use: 98.9% (opus) and 98.7%
(haiku) of input tokens were prompt-cache reads.

Hand-check of the cold start (one rater, a model, see the top of this page): every answer
scored wrong at medium trust (39) and a random 30 scored right.

| scored | right | right, presented differently | defensible other reading | wrong | scorer or gold artefact |
| --- | --- | --- | --- | --- | --- |
| wrong at medium trust (39) | 0 | 28 | 4 | 1 | 6 |
| right, random (30) | 29 | 1 | 0 | 0 | 0 |

"Presented differently": MRR where the question says revenue (the reading says so), a count
instead of a list, a missing side column (service, version, renewal date), top 10 where the
question says five, a gold query capped at 20 or 30 rows. Defensible other readings: due date
for issue date (Q0061), Enterprise as the plan tier (Q0085), "how big" as headcount (Q0001),
"open" as status open only (Q0118). Artefacts: the required columns include a column the
question does not ask for (Q0007, Q0235, Q0236; Q0060, Q0063 and Q0066 ask for a total and the
scorer also wants an invoice count). The one wrong answer: Q0087 drops the "active"
subscription filter the question states. The rater also noted readings that do not match the
query served: a reused template's reading names the values of the question it was written for
(a known limitation), and in one case (Q0080) the reading claims a status filter the query
lacks.

The cold-start answers scored wrong at medium trust (required scorer), by id: Q0001, Q0007,
Q0060, Q0061, Q0063, Q0066, Q0079, Q0080, Q0082, Q0085, Q0086, Q0087, Q0089, Q0107, Q0118,
Q0157, Q0158, Q0160, Q0161, Q0172, Q0188, Q0190, Q0234, Q0235, Q0236, Q0237, Q0240, Q0242,
Q0244, Q0245, Q0247, Q0248, Q0368, Q0385, Q0386, Q0388, Q0389, Q0420, Q0423 (18 of the 39 do
not even overlap the gold). No answer was served at high trust in the cold start; none of the
7 served at high trust on the second pass was scored wrong.

### Held-out paraphrases: does reuse hold?

The 50 held-out paraphrases are worded differently from every cold-start question and carry
other parameter values (another customer, team, region, date window). Every one of their 50
shapes had been answered in the cold start. 37 (74%) were served from a stored template with
no writer call, and 32 of those 37 (86.5%) were right on the required scorer; 12 (24%) went to
the writers again (no stored template was accepted as a match) and 11 of those were right; 1
was ambiguous. The 5 reused answers scored wrong (Q0024, Q0110, Q0191, Q0249, Q0426) were not
hand-checked.

What this shows: on this synthetic set, three quarters of the paraphrases with new values
reuse what the writers wrote, at the same accuracy as the writers themselves (86.5% against
80.2%), for about a fifth of the cost ($0.0015 against $0.0086 per question on those two
paths). A quarter still pay the writers. It does not show that this holds for real users'
questions: the paraphrases are generated, 3 to 4 per shape.

### Cheaper writers: haiku + haiku with the alternate prompt

The first 150 questions of the same seeded order, cold start, each pair once from an empty
memory store (the default pair's row is the first 150 of the run above):

| writers | n | required: unresolved / stand-in / oracle | exact | overlap | went to writers | writers agreed | ambiguous | scored wrong at medium trust | cost / question | latency median / p95 | writer path median |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| opus + haiku, same prompt (default) | 150 | 119 / 128 / 128 | 25 | 116 | 78 | 64 (82%) | 14 | 14 | $0.0047 | 3.54 / 9.45 s | 5.9 s |
| haiku + haiku, alternate second prompt | 150 | 111 / 113 / 115 | 20 | 116 | 76 | 69 (91%) | 7 | 26 | $0.0011 | 3.21 / 9.05 s | 6.2 s |

The cheap pair costs about a quarter as much per question and agrees more often, but its
agreement is weaker evidence: it served almost twice as many answers scored wrong at medium
trust (26 against 14, not hand-checked) and is 8 questions lower on the headline. Two calls
to one model agree on the same mistakes more often than two different models. The default
pair stays the default; the cheap pair is available as `SHUTTLE_WRITERS=cheap` for callers
who accept that trade-off.

### Schema notes on and off

The first 100 questions of the same order, cold start, default pair, from an empty memory
store; notes on is the first 100 of the run above, notes off is one run with
`SHUTTLE_SCHEMA_NOTES=off`:

| schema notes | n | required: unresolved / stand-in / oracle | exact | overlap | went to writers | writers agreed | ambiguous | scored wrong at medium trust | cost / question | latency median / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| on | 100 | 80 / 86 / 86 | 14 | 77 | 59 | 48 | 11 | 6 | $0.0051 | 4.14 / 10.34 s |
| off | 100 | 83 / 85 / 85 | 16 | 81 | 63 | 56 | 7 | 8 | $0.0049 | 4.57 / 8.83 s |

No measurable effect on a graph with clear names: the arms differ by 3 questions or fewer on
every accuracy figure, one run each. With notes on, 4 more questions came back ambiguous.
On a graph with cryptic names the picture is different: see "Badly named schemas" below. The notes
are kept on (they cost nothing measurable and the demo uses them), but this run does not show
that they help.

### A public graph through the whole loop: northwind

30 questions sampled (seed 7) from the text2cypher northwind set, from an empty memory store,
default pair, then the same 30 again. The store and questions are not in this repository.
There are no required-column lists for this set, so the headline scorer falls back to exact.

| phase | n | registry / writers / ambiguous / refused | exact: unresolved / oracle | lenient | overlap | cost / question | latency median / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cold start | 30 | 2 / 25 / 3 / 0 | 12 (40%) / 13 | 16 | 18 | $0.0056 | 5.08 / 7.49 s |
| same questions again | 30 | 27 / 0 / 3 / 0 | 12 / 13 | 16 | 18 | $0.00004 | 0.01 / 0.68 s |

The writers answered 12 of 25 exactly right; both registry hits in the cold start were a
stored template reused for a question it did not answer (scored wrong). 15 of 27 answers
served at medium trust are scored wrong by exact rows (not hand-checked; benchmark gold
chooses columns and limits the questions do not state). Registry only, earlier: 0 of 30. The
second pass shows what the loop buys on a public graph: the same accuracy, paid once.

```sh
uv run python scripts/stream.py --store northwind.rl --questions northwind-questions.jsonl --split all \
    --sample 30 --phases cold,again --cache-dir ~/.cache/shuttle-stream --out-dir results/northwind
```

```sh
# the loop: cold start, second pass, held-out paraphrases, remaining unanswerable questions
uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --out-dir results/test
# cheaper pair, first 150 of the same order
uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test \
    --sample 150 --phases cold --primary claude-haiku-5-5 --second claude-haiku-5-5 \
    --second-prompt alternate --cache-dir ~/.cache/shuttle-stream --out-dir results/cheap
# schema notes off, first 100
SHUTTLE_SCHEMA_NOTES=off uv run python scripts/stream.py --store data/company.rl \
    --questions data/questions.jsonl --split test --sample 100 --phases cold \
    --cache-dir ~/.cache/shuttle-stream --out-dir results/notes-off
# the same from the caches only (no writer call; stops at the first uncached prompt)
uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test \
    --cache-dir ~/.cache/shuttle-stream --cached-only
```

Costs: the cold start of 282 questions cost $1.13 in all, the second pass $0.087, the
paraphrases $0.17. The answerability decision alone, on all 483 questions (threshold chosen on the
dev split, measured before this run): 31 of the 32 unanswerable questions are refused before
any writer is called; about 8 of 451 answerable ones are refused wrongly. In this run 32 of
32 unanswerable questions asked were refused and 1 of 262 answerable cold-start questions was
refused wrongly.

## Compound questions

40 compound questions on the company graph (10 kinds, 2 to 4 gold lookups each, 92 gold
lookups, 168 gold key facts; `bench/sets/compound.jsonl`). The registry was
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

### The same with the proposer and the writers on

The same 40 questions, seed templates and exclusions, with `--proposer --writer` (sub-questions
written by `claude-haiku-5-5` when routing to the stored templates fails; a sub-question no
template answers goes to the default writer pair), schema notes on. One run, 2026-12-09.

| | pass 1 | pass 2 (same questions again) | follow-up (23 of the "repeat" set) |
| --- | --- | --- | --- |
| questions | 40 | 40 | 23 |
| routed to stored templates / proposed sub-questions | 31 / 9 | 30 / 10 | 22 / 1 |
| templates used = gold shapes (exact set) | 35 (87.5%) | 32 (80%) | 19 (82.6%) |
| same lookups with the same parameters | 31 (77.5%) | 30 (75%) | 19 |
| gold lookups whose rows a step returned | 89 of 92 (96.7%) | 88 of 92 (95.7%) | 53 of 54 |
| steps answered from the registry | 90 of 96 (93.8%) | 96 of 97 (99.0%) | 54 of 54 |
| every step answered | 39 (97.5%) | 40 (100%) | 23 |
| key facts in the bundle as a cell | 130 of 168 (77.4%) | 137 of 168 (81.5%) | 87 of 99 |
| key facts as a cell, a row count or a column sum | 145 of 168 (86.3%) | 150 of 168 (89.3%) | 93 of 99 |
| questions with every key fact found | 25 (62.5%) | 26 (65%) | 19 (82.6%) |
| decision / generation calls per question | 5.6 / 0.48 | 2.15 / 0.25 | 0.91 / 0.04 |
| cost per question | $0.0056 | $0.0020 | $0.00082 |
| latency, median / p95 | 2.41 s / 13.2 s | 0.57 s / 6.9 s | 0.55 s / 2.1 s |

Against the run with the writers off: more lookups returned (89 against 85 of 92) and almost
every question complete (39 against 34 of 40), at about twice the cost of a first ask. Worse
than expected: **a repeat is no longer free.** Every question asked again made at least one
new decision call, because the templates the writers registered during pass 1 change the
routing decision's state, so the recorded judgment no longer matches; 6 questions routed to
stored templates in pass 1 went to the proposer in pass 2 (C06, C07, C20, C21, C33, C36), and
the exact-set figure fell from 35 to 32. `plan replay` re-derived all 103 plans with 0
divergences and 0 model calls. The prose synthesis of a compound answer was not measured
(`compound_eval.py` has no switch for it).

```sh
uv run python scripts/compound_eval.py --store data/company.rl --seed-questions data/questions.jsonl \
    --compound compound.jsonl --exclude-sources single.jsonl repeat.jsonl dev.jsonl --passes 2 \
    --follow repeat.jsonl --proposer --writer --cache ~/.cache/shuttle-eval/compound-decisions.jsonl \
    --generate-cache ~/.cache/shuttle-eval/compound-generations.jsonl --out results/compound-writers.jsonl
```

### Schema drift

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

## Two stores (Relate graph + SQLite)

### Decision model only, gold templates seeded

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

### SQL written by the writers, nothing seeded

`scripts/sql_eval.py --writer`: no gold template is seeded; the registry starts empty and the
default writer pair writes SQL for the SQL-only questions (asked first), and what it agrees on
is registered and reused. Cross-store questions are then asked through the plan runner and
through `ask`. One run, 2026-12-09, schema notes on for the graph. "Right" is rows equal to
gold on the required columns (no template or parameter check is possible without seeds).

| Measure | First pass | Asked again |
| --- | --- | --- |
| Routing (one decision each) | SQL-only 38 of 45 to the SQL store, 7 to "several"; graph 39 of 40; cross-store 20 of 20 to "several" | |
| SQL-only questions through `ask` (n = 45) | **37 right**, 3 wrong (medium trust), 5 handed to the plan runner and unanswered; 18 answered by the writers, 22 from templates the writers had registered earlier in the pass; mean $0.0020 (writers included), median 1.46 s | **38 right**, 3 wrong, 4 unanswered; all 41 answers from the registry; mean $0.00023, median 0.33 s |
| Cross-store questions, plan runner (n = 20) | **0 right**: no graph-side template exists, so no plan could be routed, and the single-store fallback cannot join stores | 0 right |
| Cross-store questions through `ask` (n = 20) | 15 handed to the plan runner (0 right); 5 answered from one store, 3 of them scored right on the required columns (not hand-checked) | |

The 3 wrong SQL answers (S0005 to S0007, payments in one calendar month) are one
writer-written template reused for three months; its query ends the window with `<=` where the
gold uses `<` the first of the next month, the likely cause (not verified). The 5 unanswered
are questions the store decision sent to "several" (customer questions both stores hold). The
writers' repair turn was not counted separately. Writer spend: $0.124 for 51 writer calls.

So the SQL writers work on their own (37 of 45 with no seeded template, against 44 of 45 with
gold templates seeded), but **cross-store questions: 0 of 20 right with nothing seeded,
against 20 of 20 with gold templates seeded.** The cause is the same in all 20: the plan
runner routes each part of the question to a stored template and does not ask the writers for
a part no template covers; the SQL-only pass registers finance templates only, so the graph
side of every plan was missing, and the runner fell back to answering the whole question from
one store. (This is the "before"; the plan runner now writes a missing step, see the next section.)

```sh
uv run python scripts/sql_eval.py --store data/company.rl --sql data/finance.sqlite --writer \
    --cache ~/.cache/shuttle-sql-eval/decisions.jsonl \
    --generate-cache ~/.cache/shuttle-sql-eval/generations.jsonl --out results/sql-writers.jsonl
```


### Cross-store steps written by the writers, nothing seeded

The plan runner now writes a step no stored template covers (`plan/cross.py`,
`plan/crosswrite.py`): one recorded `generate` call proposes at most 3 sequential steps (each a
store and a self-contained sub-question; for a fed step the column of the earlier result that
carries the key and the column of its own store that holds it), each step goes through the
ordinary `ask` of its store (writers, agreement, template registered), and the fed step is asked
with 3 sample key values named so the SQL writers write `column IN (:ids)`; the registered
template is then served again with the list parameter bound to the full earlier column. The
proposed key is checked by value overlap against the store (at least 50%) before anything is
fed. Same command as the SQL writers run above (the cross-store measure runs after the SQL-only
questions, which registered finance templates first), one run, 2026-12-09:

| Measure (n = 20) | Before (0 right) | After, first ask | After, asked again |
| --- | --- | --- | --- |
| Cross-store questions, plan runner, exact rows on the required columns | 0 | **13 right**, 20 planned and joined | 13 right |
| Cost and calls | | mean $0.0077 per question (writers, proposal and decisions; 58 decision calls), median 0.83 s | mean $0.0010 (29 decision calls), median 0.46 s |
| Cross-store questions through `ask` | 15 handed to the plan runner, 0 right | 20 handed to the plan runner, 13 right | |

The 7 not right are all the NPS shapes (X0005 to X0008, X0014 to X0016): the joined rows have
the right count, but the writers return `avg(score)` unrounded where the gold has
`round(avg(score), 2)`. Two such writer queries were read in the generation cache; the other
five were not read and the rows were not compared by hand. Spend for this measurement (with the
smoke run before it): Anthropic $0.258 writers, OpenRouter $0.069 decisions.

## Badly named schemas: field meanings on the cryptic twin

The twin is the small demo company under terse names (`shuttle demo cryptic`): 15 labels, 30
relationship types, 113 properties renamed per owner, coded enum values, a few misleading
names; the SQLite finance store is transformed too. The mapping is written to `key/` beside
the stores and is never read by anything that builds a prompt. 483 graph, 45 SQL and 20
cross-store gold queries are rewritten through the mapping and each result compared with the
original's (0 differ). Questions are unchanged plain language.

Conditions, each run once on the same 100 questions (`scripts/stream.py --split test --sample
100 --seed 7`; 8 of the 100 are unanswerable), writers claude-opus-5-5 + claude-haiku-5-5 in
agreement mode, decisions google/gemini-decision-1, an ambiguous outcome counted as not right
(in brackets: right if a caller picks the first reading):

| Condition | n | Right | Served wrong | Ambiguous | Refused (answerable) | From registry | Cost per question | Median latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| (a) baseline tool-loop agent, haiku | 100 | 60 | 28 | - | 12 | - | $0.0017 | 8.1 s |
| (b) shuttle, no meanings, cold | 100 | 63 (67) | 15 | 9 | 13 | 26 | $0.0058 | 5.6 s |
| (b) asked again | 100 | 68 (71) | 15 | 5 | 12 | 60 | $0.0004 | 0.0 s |
| (b) held-out paraphrases | 43 | 26 (28) | 8 | 3 | 6 | 15 | $0.0058 | 5.6 s |
| (c) shuttle, drafted meanings, cold | 100 | 77 (78) | 17 | 2 | 4 | 29 | $0.0094 | 5.3 s |
| (d) asked again | 100 | 80 (81) | 19 | 1 | 0 | 81 | $0.0016 | 0.0 s |
| (d) held-out paraphrases | 43 | 36 (37) | 5 | 2 | 0 | 21 | $0.0105 | 4.5 s |

The baseline agent is the smallest equivalent of the head-to-head harness's baseline arm,
built for this test and kept outside the repository: Messages API, a manual loop of at most 25
turns, two tools (`get_schema`, `read_cypher`: read-only, 15 s, 50 rows), told to explore the
data to work out what names and codes mean, a final structured answer whose table is scored
with the same required-columns scorer. It used 3.8 turns on average (at most 7), refused 19
questions (7 of the 8 unanswerable ones among them) and its prompt cache was read on every
question. Total spend: baseline $0.17; (b) $0.75 writers + $0.11 decisions; (c)+(d) $1.31
writers + $0.23 decisions.

Drafting (`shuttle describe`, once): 158 schema elements in 4 batches, 6 calls to
claude-opus-5-5 (two batches came back with one element and were asked again for the rest),
$0.37, 100 s of model time, 5,808 cached prompt tokens read on calls 2 to 6; 234 meanings
stored (158 elements, 76 values).

Drafted meanings against the hidden mapping. Judge: claude-sonnet-5-5, no person. Rubric:
*right* = the same business concept and role as the original name and note, wording aside;
*partly* = the right family but missing or blurring what distinguishes the element, or hedging
between the truth and something else; *wrong* = another concept or role, or only a
restatement of the cryptic name. 9 stored value meanings are for plain-word values the mapping
does not code and were not graded.

| | n | Right | Partly | Wrong |
| --- | --- | --- | --- | --- |
| Labels | 15 | 14 | 1 | 0 |
| Relationship types | 30 | 30 | 0 | 0 |
| Properties | 113 | 103 | 8 | 2 |
| Coded values | 67 | 53 | 10 | 4 |
| All | 225 | 200 | 19 | 6 |
| Drafted with high confidence | 141 | 137 | 4 | 0 |
| ... medium | 72 | 59 | 9 | 4 |
| ... low | 12 | 4 | 6 | 2 |

The hypothesis holds on this twin: meanings drafted from the data make shuttle clearly better
than itself without them (77 against 63 cold) and than a plain agent exploring on its own
(60). What the run does not show is how much of (d) comes from use: by the end of the cold
pass 660 usage records sat on 131 definitions (89 templates), consolidated into the prompts
in six steps, but (d) differs from (c) by the registry as well, and from (b) by the drafted
meanings as well. One run per condition; the pipeline is not deterministic.

## Real public data: NTSB aviation accidents

One year (2022) of the NTSB aviation accident database, loaded with its own table and column
names (`events.ev_highest_injury`, `aircraft.far_part`, `injury.inj_person_category`) and
foreign keys as relationships: 18,579 nodes. 30 first asks (3 unanswerable) and 10
rewordings, gold written by hand against the official data dictionary. Agent
`claude-haiku-5-5`, `bench/` unchanged. Strict scorer; in brackets after a hand check of
every miss (by a model).

| Condition | First asks (30) | Rewordings (10) | $ / question | Median s | From memory |
| --- | --- | --- | --- | --- | --- |
| plain, run 1 / run 2 | 29 (30) / 30 | 10 / 10 | 0.0012 / 0.0008 | 6.3 / 6.3 | - |
| shuttle teach, no meanings | 30 | 8 (10) | 0.0017 | 7.5 | 0 / 1 |
| shuttle teach, drafted meanings, run 1 / run 2 | 29 (30) / 28 (30) | 9 (10) / 9 (10) | 0.0031 / 0.0030 | 7.1 / 7.2 | 0-2 |
| asked again on run 1's memory | 29 (30) | 9 (10) | 0.0016 | 4.9 | 17 / 4 |

The plain agent is already at the ceiling on this graph: the codes are cryptic but mnemonic,
and it samples values before filtering. shuttle does not win on accuracy here and costs more
per first ask; the repeat is the fastest condition. Drafting cost $0.45 to $0.49 once per
memory; 57 of 60 sampled drafted field meanings match the official dictionary (2 partly, 1
wrong; judged by a model). The run found a bug (a first `ask` without a `caller`, called in
process, failed with a tool error), fixed with it. Full write-up, the data's own
inconsistencies and the commands: [real-data.md](real-data.md).

## The agent benchmark

`bench/` ([bench/README.md](../bench/README.md)) is the harness behind every agent-in-the-loop
row in this file. One loop and one scorer serve every arm; only the tools change. Summary
tables with n per row are in `bench/summary/`.

The table below covers the whole head-to-head on the company graph. It compares a plain agent
(A: complete schema plus a read-only Cypher tool) with the same agent given shuttle in writers
mode, prompt V2:

- **B:** cold, an empty memory;
- **C:** warm, the memory B left.

These rows were recorded against shuttle before teach mode existed. Dollars are per question.

| Model | Set | n | A right | A $ | B/C right | B/C $ | A / B/C median s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| haiku | single, first asks (B) | 70 | 62 | 0.0017 | 61 | 0.0102 | 7.8 / 10.2 |
| haiku | single2, other wordings (C) | 68 | 58 | 0.0017 | 59 | 0.0075 | 7.8 / 8.2 |
| haiku | compound (B) | 40 | 38 | 0.0019 | 38 | 0.0145 | 9.2 / 15.0 |
| haiku | repeat stream, in order (B to C) | 120 | 93 | 0.0015 | 89 | 0.0057 | 8.7 / 6.7 |
| sonnet | sonnet40, first asks (B) | 40 | 35 | 0.0211 | 37 | 0.0148 | 6.1 / 9.3 |
| sonnet | sonnet40p, other wordings (C) | 30 | 27 | 0.0204 | 27 | 0.0103 | 7.9 / 4.8 |

- **Accuracy is level.** No difference is outside one-run noise.
- **Cost with Haiku:** the writers (Opus + Haiku) are 64 to 80% of shuttle's cost. Questions
  served from memory cost about what the plain agent costs, $0.0011 to $0.0022, at a lower
  median latency of 4 to 5 s.
- **Cost with Sonnet:** the agent's own tokens dominate, and shuttle roughly halves the turns.
  It is 30% cheaper cold and 50% cheaper warm.
- **Cheap writer pair** (`--mode cheap`): cold single at 61 of 70 for $0.0025 per question.
- **First prompt (V1, `--prompt v1`):** it invited the agent to reword questions into schema
  terms. Only 7 of 115 asks were verbatim, so stored queries were rarely matched: 57 of 70
  right at $0.0154 per question. V2 tells the agent to pass the question as asked.

Hand check, by one rater, of all 40 questions on which the arms disagreed plus 25 random
agreements:

- **Scorer misses:** the scorer had marked 25 correct answers wrong, 14 plain and 11 shuttle, and
  no wrong answer right. Corrected, A and B/C are 63 and 64 on single, 61 and 61 on single2,
  101 and 94 on repeat, 36 and 37 on sonnet40, and 28 and 28 on sonnet40p.
- **shuttle's repeat stream:** 6 of B/C's 10 real errors in the disagreements come from one
  stored template. It answered every "invoice status mix" question with paid, open and overdue
  only, so reuse spread its blind spot.

Re-run with `bench/` as committed, on the current build, Haiku, one run each:

| Condition | n | Right | Agent $ | shuttle $ | Total $ | Median s | From memory |
| --- | --- | --- | --- | --- | --- | --- | --- |
| plain, single | 70 | 62 (88.6%) | 0.0016 | - | 0.0016 | 7.2 | - |
| shuttle teach, single, cold | 70 | 59 (84.3%) | 0.0015 | 0.0004 | 0.0020 | 8.4 | 8 |
| shuttle teach, single2, warm | 68 | 56 (82.4%) | 0.0012 | 0.0004 | 0.0016 | 6.8 | 27 |

The plain row reproduces the recorded one: 62 of 70 right, $0.0016 against $0.0017. The teach
rows come in 4 and 5 questions below the teach rows in [Teach mode](#teach-mode) (63 of 70 and
61 of 68). Those rows were measured with an earlier version of this loop whose teach prompt was
not kept. The prompt here (`SYSTEM_SHUTTLE_TEACH` in `bench/agent_bench/prompts.py`) is new.
All 23 misses are on the scorer's terms (22 mismatches, 1 refusal) and were not hand-checked.
Until a second run shows otherwise, read teach mode as level with the plain agent or a few
points below it, at the plain agent's cost.

```sh
cd bench
uv run python -m agent_bench run --arm plain --set single
uv run python -m agent_bench run --arm shuttle --mode teach --set single --name teach-single
uv run python -m agent_bench run --arm shuttle --mode teach --set single2 \
    --memory runs/memory/teach-single.rl --name teach-single2
```

Spend for the re-run: Anthropic $0.29 (agent only), OpenRouter $0.06 (decisions).

### Teach mode in three repetitions

Two more repetitions of the same two commands, with the published bench code (commit
`7e3b7f2`), the Haiku agent and a new, empty memory per repetition. The first repetition is
the re-run in the table above. Nothing was changed between repetitions.

| | n | Repetition 1 | Repetition 2 | Repetition 3 | Plain agent |
| --- | --- | --- | --- | --- | --- |
| First asks (`single`), right | 70 | 59 | 61 | 61 | 62 |
| Later asks (`single2`), right | 68 | 56 | 60 | 59 | 58 |

- Read teach mode as **level with a plain agent, within a few questions either way**: 59 to
  61 of 70 against 62 on first asks, 56 to 60 of 68 against 58 on later asks.
- The earlier run in [Teach mode](#teach-mode), which scored 63 and 61, used a prompt that
  was not kept. It is not one of these repetitions and should not be quoted as the result.
- Served from memory, over the three repetitions: 10 to 16% of first asks and 28 to 40% of
  later asks.
- Cost per question in repetitions 2 and 3: $0.0025 to $0.0034 on first asks and $0.0022 to
  $0.0028 on later asks. Repetition 1 cost $0.0020 and $0.0016. The plain agent cost $0.0016
  to $0.0017. So teach mode did not cost less than the plain agent in these runs, and in two
  of three repetitions it cost more.
- The per-question records of repetitions 2 and 3 are not in the repository, and
  `bench/summary/bench-runs.csv` holds repetition 1 only. The misses were not checked by hand.

### Teach mode, three more repetitions

Three further repetitions of the same two commands at a later commit (`90b7a0e`), again with the Haiku
agent and a new, empty memory per repetition. Nothing was changed between repetitions. All
six runs had no failed decision calls.

| | n | Repetition 4 | Repetition 5 | Repetition 6 | Plain agent |
| --- | --- | --- | --- | --- | --- |
| First asks (`single`), right | 70 | 61 | 60 | 60 | 62 |
| Later asks (`single2`), right | 68 | 61 | 60 | 61 | 58 |
| First asks from memory | 70 | 6 | 6 | 10 | |
| Later asks from memory | 68 | 26 | 29 | 26 | |

- These agree with the first three: over all six, 59 to 61 of 70 on first asks against 62,
  and 56 to 61 of 68 on later asks against 58. The reading stays **level with a plain agent,
  within a few questions either way**.
- Served from memory: 9 to 14% of first asks and 38 to 43% of later asks here; 28 to 43% of
  later asks over all six.
- Cost per question: $0.0019 to $0.0020 on first asks and $0.0016 on later asks, against
  $0.0016 to $0.0017 for the plain agent. Median 7.9 s on first asks, 6.4 to 7.1 s on later
  asks. Teach mode did not cost less than the plain agent.
- The per-question records of these repetitions are not in the repository. The misses were
  not checked by hand.

## Teach mode

An agent in the loop, measured with the agent benchmark in `bench/` ([bench/README.md](../bench/README.md)): a
`claude-haiku-5-5` agent (Messages API, manual tool loop, prompt caching, a final structured
answer scored with the required-columns scorer) on the small company graph, schema notes
off, decisions `google/gemini-decision-1`, the hashed bag-of-words embedder (no embedding
model installed). Each condition was run once; the pipeline and the agent are not
deterministic, and differences of one or two questions are within what a second run would
move. The plain-agent and writers rows are that harness's own recorded runs on a byte-identical
store, not re-run here.

Sets: S is 70 questions (60 answerable, 10 not). P is 68 other questions, 58 of them of the
same kind as an S question with other values or wording (10 unanswerable). Memory is empty
before S. "From memory" counts questions the agent answered from `ask` alone, without
running a query of its own; cost and latency are per question; shuttle's cost is its decision
calls (teach) or decisions plus writers (writers mode).

| Condition | n | Right | Agent cost | shuttle cost | Total | Median latency | From memory | Wrong from memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| First asks (S), plain agent with `run_cypher` | 70 | 62 (88.6%) | $0.00170 | - | $0.00170 | 7.8 s | - | - |
| First asks (S), shuttle `writers` | 70 | 61 (87.1%) | $0.00091 | $0.00929 | $0.01019 | 10.2 s | 10 (14%) | 0 |
| First asks (S), shuttle `teach` | 70 | 63 (90.0%) | $0.00139 | $0.00036 | $0.00175 | 7.9 s | 7 (10%) | 1 |
| Later asks (P), plain agent | 68 | 58 (85.3%) | $0.00169 | - | $0.00169 | 7.8 s | - | - |
| Later asks (P), `writers`, memory from S | 68 | 59 (86.8%) | $0.00086 | $0.00663 | $0.00748 | 8.2 s | 28 (41%) | 3 |
| Later asks (P), `teach`, memory from S: shortlist 8, match floor 0.9 | 68 | 61 (89.7%) | $0.00122 | $0.00032 | $0.00154 | 7.1 s | 18 (26%) | 2 |
| ... shortlist 15, match floor 0.9 | 68 | 61 (89.7%) | $0.00127 | $0.00044 | $0.00170 | 7.5 s | 16 (24%) | 1 |
| ... shortlist 15, match floor 0.6 with the result check (the default now) | 68 | 61 (89.7%) | $0.00110 | $0.00044 | $0.00154 | 6.6 s | 24 (35%) | 2 |
| S asked again by a second agent in its own words, memory from S | 70 | 60 (85.7%) | $0.00105 | $0.00027 | $0.00132 | 6.0 s | 25 (36%) | 1 |
| S asked again by the same agent, memory from S (default settings, after the rebase onto the field-meanings change) | 70 | 62 (88.6%) | $0.00093 | $0.00017 | $0.00110 | 4.7 s | 40 (57%) | 4 |

What this shows, and what it does not:

- **First asks: teach matches the plain agent** (63 against 62 right, $0.00175 against
  $0.00170, 7.9 s against 7.8 s). The brief is 5,600 characters on average against 11,200 for
  the whole schema; the agent still fetched the whole schema 11 times in 70 questions.
- **Later asks: teach is ahead of the plain agent by a small margin**, 61 against 58 right,
  $0.00154 against $0.00169, 6.6 to 7.1 s against 7.8 s. Questions answered from memory cost
  $0.0010 to $0.0011 and took a median of 5 s; the rest cost what a first ask costs. The
  saving is modest because only a quarter to a third of later asks came from memory.
- **The same questions again**: 40 of 70 came from memory at $0.0006 and 3.9 s each, and the
  run cost $0.00110 per question against $0.00170 for the plain agent, at the plain agent's
  accuracy (62 right). The 60 answerable questions cannot all come from memory: 40 had a
  served template after the first pass.
- **Break-even**: a first ask in teach mode cost $0.00005 more than the plain agent; a later
  ask of the same kind cost $0.00015 less and the same question again $0.00060 less, so the
  first later ask pays for the teaching. Both
  differences are small against run-to-run noise. Against `writers` mode teach is 5.8 times
  cheaper on first asks and 4.9 times on later asks at the same or better accuracy.
- **Why more is not served from memory.** Of the 58 paired P questions, the S question of the
  same kind had left a served template for 39 (the agent called `remember` for 53 of 70 S
  questions; 40 passed the result check, 13 did not: 10 of those returned no rows). At match
  floor 0.9, 14 of the 39 were answered from memory, 9 were answered by `ask` and the agent
  ran its own query anyway, and 16 were handed back: the match decision named no template or
  was under 0.9, or the reuse failed its result check (3).
- **Match floor 0.6 with the result check** (the two-threshold rule): `ask` answered 39 first
  calls instead of 30 and 24 questions were answered from memory instead of 16 to 18; the
  same two memory-served answers were scored wrong, and no new one. It is the default for
  teach mode on this evidence (one run, 68 questions).
- **A larger shortlist did not help** here (15 against 8 candidates: 16 against 18 from
  memory, within noise). Offline, with 45 templates taught from the gold queries, the right
  template for a paired P question was in the top 8 of the search for 91% and in the top 15
  for 98%; searching the stored wordings as well moved the top 8 from 90% to 91% and, for an
  S question asked again, the top 1 from 85% to 90%. With the hashed embedder the wordings
  add little; the full-text arm does most of the work.
- **A second agent, other words.** A differently instructed agent (an "analyst on duty" that
  restates each request as its own question; it reworded 48 of 70) got 25 answers from the
  memory the first agent taught, 24 of them right, at $0.0009 and 4.9 s each. Its overall
  accuracy was lower than the plain agent's (60 against 62) because its restatements
  sometimes changed the question (a product became "the customer"): 36 of its 45 own
  queries were right.

Answers served from memory and scored wrong, checked by hand (the judge was a model, Claude,
reading the question, gold query, stored query and rows; no person checked). In the runs on
S and P: 3 distinct questions (7 servings across the runs), from two taught templates. One template counts a
team's tickets through incidents as well as features where the gold counts features only;
the taught query passed its result check (p = 0.92) and was then served to two later
questions (same ranking of services, counts higher by 2 to 3). It is a different reading, stated in the answer, and
wrong against the gold. The other returns the incidents a customer raised tickets about
without the affected services the gold lists: incomplete rather than false. Neither answer
carried a warning beyond trust `medium` and the reading. When S was asked again, 4 of the 40
answers from memory were scored wrong: three were the stored queries of questions the agent
had already answered wrongly the first time (its mistake, verified and then repeated), and
one was a query whose first answer had been scored right only because the agent also gave a
second reading in prose (invoices by due date, where the gold reads issue date).

What protects against a wrong taught query: it is never served on the agent's word (13 of 53
taught queries were kept unserved); a result with no rows is never verified; a reuse the
match decision is unsure of is checked again and a failed check stops the template being
served; a schema change, correction or contradiction demotes it. What does not: the check
judges plausibility from the question, the query and a sample of rows, so a query that
answers a nearby question with plausible rows passes, as above. Not measured: an agent
deliberately teaching wrong queries; exact shares under a learned embedding model; more than
one run per condition.

Commands (the store is the one `shuttle demo setup` builds):

```sh
# the benchmark's teach arm: cold on S, then warm on P with the same memory (from bench/)
uv run python -m agent_bench run --arm shuttle --mode teach --set single --name teach-single
uv run python -m agent_bench run --arm shuttle --mode teach --set single2 \
    --memory runs/memory/teach-single.rl --name teach-single2
# what the teach arm calls, per question, through the MCP tools
SHUTTLE_MISS=teach uv run shuttle mcp --store company.rl --ledger memory.rl
# the same steps from the command line
uv run shuttle ask QUESTION --store company.rl --ledger memory.rl --miss teach --json
uv run shuttle run QUERY --params JSON --question QUESTION --store company.rl --ledger memory.rl --json
uv run shuttle remember ANSWER_ID --store company.rl --ledger memory.rl --json
```

Spend for these runs: Anthropic $0.49 (the haiku agent; no writer model was called), OpenRouter $0.14 (decisions).

## An agent with Relate's stock MCP server

The same agent benchmark as in [Teach mode](#teach-mode) (`bench/`, `--arm relate-mcp` with
`RELATE_BIN` set to the binary), with
one more arm: the same `claude-haiku-5-5` agent, prompt, scorer and questions, but its two
tools are the ones Relate's own MCP server lists in read-only mode (`read_cypher` and
`get_schema`, relate-mcp 1.6.0), with the server's names, descriptions and results passed
through unchanged. One run per set; n is the number of questions.

| Set | Agent + Relate's stock MCP server | Agent + the harness's own run-query tool and full schema | shuttle, teach mode |
| --- | --- | --- | --- |
| First asks (n = 70) | 54 right (77.1%), $0.0025 per question | 62 (88.6%), $0.0017 | 63 (90.0%), $0.00175 |
| Later asks of the same kinds (n = 68) | 54 (79.4%), $0.0028 | 58 (85.3%), $0.0017 | 61 (89.7%), $0.00154 |
| Compound questions (n = 40) | 33 (82.5%), $0.0033 | 38 (95.0%), $0.0019 | not run in teach mode |

Paired on the same questions, stock arm wrong and plain arm right against the reverse: 11
against 3 on first asks (exact McNemar p = 0.057), 6 against 2 on later asks, 7 against 2 on
compound; pooled 24 against 7 (p = 0.003). Per-set differences of a few points are noise.

Where the gap comes from: the stock `get_schema` infers the schema from a sample, which
keeps it fast on a large graph. With no argument, and with `sample_size` 200 or 1000, its
Ticket entry does not list `LINKED_TO_INCIDENT`, a relationship type that 74 of 515 tickets
have; only `sample_size: -1` (the whole graph) adds it. The agent passed 200 in 172 of 179
calls. On the 39 questions whose gold query needs that relationship the stock arm got 18
right and the plain arm 34; on the other 139 questions they were level (123 against 124).
An agent told to always ask for the full sample would likely close most of the gap. The
stock server also returns the query plan and timings with every result and applies no row
cap, so the agent read 40 to 110% more input tokens per question; that cost money, not
accuracy.

What this is not: a general comparison with Relate's server. It is one graph, one agent
model, one run, and one rare relationship type decides it. The harness's own schema tool,
and shuttle's stored schema, are built from `db.schema.nodeTypeProperties`,
`db.schema.relTypeProperties` and `db.schema.visualization`, which are complete; shuttle
reads them once and keeps the result in the memory graph.

## One question in five wordings

16 kinds of question, each asked in 5 wordings (80 asks, `bench/sets/consistency.jsonl`), same
benchmark, `claude-haiku-5-5` agent. Counted: right answers, and kinds for which all five
wordings got the same result set (an answer the scorer accepts is the result set "gold").

| Arm | Right of 80 | Kinds with one result set, of 16 | Mean distinct result sets per kind | Cost per question |
| --- | --- | --- | --- | --- |
| Plain agent, repetition 1 | 63 (78.7%) | 9 | 1.88 | $0.0016 |
| Plain agent, repetition 2 | 61 (76.2%) | 10 | 2.00 | $0.0016 |
| Plain agent, repetition 3 | 63 (78.7%) | 9 | 2.00 | $0.0013 |
| Plain agent, repetitions 1 to 3 pooled (15 answers per kind) | 187 of 240 (77.9%) | 8 | 3.25 | |
| Agent with shuttle, writers mode, one memory, one pass | 70 (87.5%) | 11 | 1.44 | $0.0078 |

The per-repetition rows compare like with like (5 answers per kind). shuttle had one pass:
with its memory, a second pass is a different condition. Of the plain agent's 8 kinds with
more than one result set (pooled), 6 differ in how the question was read:

- ARR or MRR, and active or all subscriptions;
- whether a trial customer counts as active, which affects two kinds;
- whether pending or resolved tickets are open;
- tickets via features, via incidents or both;
- one ARR ranking done by MRR.

The other 2 differ only in presentation (invoice rows or per-customer totals; one list the
scorer did not accept).

Of shuttle's 5 such kinds, 3 differ in reading:

- ARR by product, where no arm was right;
- 5 active or 6 accounts including a churned one;
- one answer grouped per feature.

The other 2 differ in presentation (a total or the invoice list; one compound answer with
extra columns). The split is one rater's reading.

shuttle ran in writers mode here, which costs several times more per question than teach
mode; the same test was not run in teach mode. A stored query fixes one reading, which is more
consistent but not more correct unless that reading is the right one.

```sh
uv run python -m agent_bench run --arm plain --set consistency --name plain-consistency-1   # and -2, -3
uv run python -m agent_bench run --arm shuttle --mode writers --set consistency --name writers-consistency
uv run python -m agent_bench consistency runs/plain-consistency-*.jsonl
```

## Hybrid template shortlist against every template in the decision state

Registry only, gold templates seeded per shape (`scripts/eval.py --register per-shape --sample
120`, with `--shortlist-above 0` against `--shortlist-above 25 --shortlist-top 15`), decisions
google/gemini-decision-1, one run each. No local embedding model was installed, so the vector
arm used the hashed bag-of-words embedder beside the full-text and graph arms. The question
set has about 60 distinct shapes, so 40 and 60 templates are the sizes it can seed.

| Templates | Decision state | n | Correct | Served wrong | Cost per question |
| --- | --- | --- | --- | --- | --- |
| 40 | all templates | 120 | 91 | 0 | $0.00071 |
| 40 | hybrid shortlist, top 15 | 120 | 78 | 0 | $0.00035 |
| 60 | all templates | 120 | 94 | 0 | $0.00099 |
| 60 | hybrid shortlist, top 15 | 120 | 82 | 0 | $0.00035 |

The shortlist halves the decision cost and keeps it flat as the registry grows, and nothing
became silently wrong, but it drops the right template often enough to lose 12 to 13 questions
in 120 (they are refused instead). That is far outside "within a point", so the default stays
at 150 (`SHUTTLE_SHORTLIST_ABOVE`). Before this change the evaluation harness's meter hid the
embedder from the shortlist, so no earlier measurement in this file exercised it either.


## Template search with real embedding models (2026-12-09)

The section above used the hashed bag-of-words embedder. This one repeats the question with
real models: `minishlab/potion-base-8M` (model2vec, 256-d, no torch) and
`google/embeddinggemma-2` (sentence-transformers, its text tower, Apache-2.0, not gated on
Hugging Face; 768-d native, Matryoshka truncation to 512, 256 or 128). EmbeddingGemma 2 is
the newest EmbeddingGemma published; there is no text-only repository, so the download is the
1.4 GB multimodal checkpoint and shuttle loads only the text tower
(`config_kwargs={"vision_config": None, "audio_config": None}`, sentence-transformers >= 6.1).
Prompts: questions get `task: search result | query: `, stored texts `title: none | text: `
(the model card's retrieval pair; on the dev split it beat the query prefix on both sides for
the vector arm alone).

### Retrieval, offline (no decision calls)

`scripts/retrieval_eval.py`: per query shape of `data/questions.jsonl` (75 answerable shapes)
the first question's gold query is an approved template, the next one or two questions are
recorded as wordings that led to it (133 wordings; used only by the `phrasings` text), and the
remaining questions are the queries. Shapes are split dev/test (35/65, seed 7); prompt choice,
dimension and fusion weights were looked at on dev (69 queries) and are reported on test (174
queries). Registries beyond 75 are padded with distractor templates written from the schema
alone (`shuttle.graph.search_eval.schema_distractors`: a property of one named node, counts
per value, nodes with a value, highest and lowest, totals per group, neighbours along a
relationship), registered and approved like the gold ones; they share the gold templates'
nouns but are not paraphrases of them. The generator runs out at 448 (company) and 438
(twin) templates, short of the 500 asked for. Recall@k is the share of queries whose gold
template is in the top k; MRR is over the top 30 (the arm `LIMIT` and fused length on the ask
path). Hybrid is the one Cypher statement (`hybrid_shortlist`, or with the `phrasings` text
`teach.search_templates`), default weights (full-text 1, vector 1, graph 0.5, wordings 1).
Texts: `question` = the canonical question (and description, empty for gold templates);
`phrasings` = that, plus each recorded wording as its own `:Question` node linked
`PHRASING_OF` and searched by its own full-text and vector index; `fields` = the question plus
the names and meanings (schema notes) of the fields the template uses.

Company graph, test split, n = 174 queries (one question = 0.6 points):

| Templates | Embedder | Text | Full-text r@5 / 8 / 15, MRR | Vector | Graph | Hybrid (one statement) | Search ms | Build s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 75 | embeddinggemma-2@256 | question | 88 / 91 / 92, 0.72 | 94 / 98 / 99, 0.83 | 82 / 85 / 91, 0.63 | **94 / 97 / 99, 0.83** | 0.7 | 0.54 |
| 75 | embeddinggemma-2@256 | phrasings | 94 / 97 / 97, 0.83 | 98 / 99 / 99, 0.91 | 82 / 85 / 91, 0.63 | **97 / 97 / 98, 0.90** | 1.2 | 0.97 |
| 75 | embeddinggemma-2@256 | fields | 91 / 94 / 97, 0.72 | 96 / 98 / 100, 0.83 | 82 / 85 / 91, 0.63 | **94 / 97 / 99, 0.83** | 0.7 | 1.25 |
| 75 | embeddinggemma-2@768 | question | 88 / 91 / 92, 0.72 | 98 / 98 / 99, 0.84 | 82 / 85 / 91, 0.63 | **93 / 96 / 99, 0.83** | 0.7 | 0.53 |
| 75 | embeddinggemma-2@768 | phrasings | 94 / 97 / 97, 0.83 | 98 / 100 / 100, 0.92 | 82 / 85 / 91, 0.63 | **97 / 97 / 99, 0.90** | 1.3 | 0.98 |
| 75 | embeddinggemma-2@768 | fields | 91 / 94 / 97, 0.72 | 96 / 99 / 99, 0.85 | 82 / 85 / 91, 0.63 | **94 / 97 / 99, 0.84** | 0.7 | 1.37 |
| 75 | hash-bow@256 | question | 88 / 91 / 92, 0.72 | 76 / 79 / 84, 0.65 | 82 / 85 / 91, 0.63 | **87 / 91 / 96, 0.74** | 0.6 | 0.05 |
| 75 | hash-bow@256 | phrasings | 94 / 97 / 97, 0.83 | 82 / 88 / 92, 0.69 | 82 / 85 / 91, 0.63 | **92 / 94 / 97, 0.82** | 1.1 | 0.04 |
| 75 | hash-bow@256 | fields | 91 / 94 / 97, 0.72 | 75 / 78 / 87, 0.62 | 82 / 85 / 91, 0.63 | **89 / 91 / 97, 0.74** | 0.6 | 0.03 |
| 75 | potion-base-8M@256 | question | 88 / 91 / 92, 0.72 | 88 / 91 / 97, 0.75 | 82 / 85 / 91, 0.63 | **91 / 95 / 98, 0.76** | 0.6 | 0.03 |
| 75 | potion-base-8M@256 | phrasings | 94 / 97 / 97, 0.83 | 94 / 97 / 98, 0.81 | 82 / 85 / 91, 0.63 | **97 / 98 / 98, 0.88** | 1.1 | 0.03 |
| 75 | potion-base-8M@256 | fields | 91 / 94 / 97, 0.72 | 83 / 90 / 96, 0.69 | 82 / 85 / 91, 0.63 | **94 / 95 / 98, 0.81** | 0.6 | 0.02 |
| 150 | embeddinggemma-2@256 | question | 83 / 89 / 91, 0.68 | 90 / 96 / 98, 0.79 | 76 / 80 / 88, 0.60 | **92 / 95 / 98, 0.78** | 0.8 | 0.88 |
| 150 | embeddinggemma-2@256 | phrasings | 92 / 95 / 97, 0.83 | 98 / 98 / 99, 0.90 | 76 / 80 / 88, 0.60 | **97 / 98 / 98, 0.89** | 1.3 | 1.3 |
| 150 | embeddinggemma-2@256 | fields | 87 / 91 / 97, 0.68 | 92 / 95 / 98, 0.76 | 76 / 80 / 88, 0.60 | **93 / 97 / 98, 0.77** | 0.8 | 1.75 |
| 150 | embeddinggemma-2@768 | question | 83 / 89 / 91, 0.68 | 94 / 96 / 98, 0.80 | 76 / 80 / 88, 0.60 | **91 / 94 / 98, 0.79** | 0.8 | 0.88 |
| 150 | embeddinggemma-2@768 | phrasings | 92 / 95 / 97, 0.83 | 98 / 99 / 100, 0.92 | 76 / 80 / 88, 0.60 | **97 / 98 / 99, 0.88** | 1.4 | 1.34 |
| 150 | embeddinggemma-2@768 | fields | 87 / 91 / 97, 0.68 | 92 / 96 / 99, 0.80 | 76 / 80 / 88, 0.60 | **92 / 97 / 98, 0.79** | 0.8 | 1.76 |
| 150 | hash-bow@256 | question | 83 / 89 / 91, 0.68 | 68 / 73 / 80, 0.58 | 76 / 80 / 88, 0.60 | **81 / 86 / 90, 0.68** | 0.6 | 0.04 |
| 150 | hash-bow@256 | phrasings | 92 / 95 / 97, 0.83 | 84 / 88 / 96, 0.71 | 76 / 80 / 88, 0.60 | **91 / 92 / 97, 0.79** | 1.1 | 0.05 |
| 150 | hash-bow@256 | fields | 87 / 91 / 97, 0.68 | 67 / 74 / 82, 0.55 | 76 / 80 / 88, 0.60 | **82 / 89 / 94, 0.68** | 0.6 | 0.05 |
| 150 | potion-base-8M@256 | question | 83 / 89 / 91, 0.68 | 86 / 90 / 95, 0.71 | 76 / 80 / 88, 0.60 | **88 / 94 / 98, 0.73** | 0.6 | 0.03 |
| 150 | potion-base-8M@256 | phrasings | 92 / 95 / 97, 0.83 | 92 / 96 / 97, 0.81 | 76 / 80 / 88, 0.60 | **95 / 97 / 98, 0.88** | 1.1 | 0.04 |
| 150 | potion-base-8M@256 | fields | 87 / 91 / 97, 0.68 | 76 / 86 / 94, 0.60 | 76 / 80 / 88, 0.60 | **90 / 94 / 97, 0.75** | 0.6 | 0.04 |
| 448 | embeddinggemma-2@256 | question | 78 / 83 / 88, 0.64 | 86 / 88 / 93, 0.70 | 67 / 72 / 82, 0.52 | **87 / 90 / 94, 0.74** | 0.9 | 2.07 |
| 448 | embeddinggemma-2@256 | phrasings | 92 / 95 / 98, 0.82 | 97 / 99 / 99, 0.89 | 67 / 72 / 82, 0.52 | **97 / 98 / 99, 0.88** | 1.5 | 2.52 |
| 448 | embeddinggemma-2@256 | fields | 78 / 84 / 88, 0.61 | 83 / 87 / 93, 0.69 | 67 / 72 / 82, 0.52 | **87 / 92 / 95, 0.71** | 0.9 | 3.66 |
| 448 | embeddinggemma-2@768 | question | 78 / 83 / 88, 0.64 | 88 / 91 / 94, 0.74 | 67 / 72 / 82, 0.52 | **84 / 90 / 94, 0.73** | 1.0 | 2.11 |
| 448 | embeddinggemma-2@768 | phrasings | 92 / 95 / 98, 0.82 | 98 / 99 / 100, 0.92 | 67 / 72 / 82, 0.52 | **97 / 98 / 99, 0.88** | 1.6 | 2.58 |
| 448 | embeddinggemma-2@768 | fields | 78 / 84 / 88, 0.61 | 83 / 88 / 93, 0.75 | 67 / 72 / 82, 0.52 | **88 / 91 / 95, 0.70** | 1.0 | 3.68 |
| 448 | hash-bow@256 | question | 78 / 83 / 88, 0.64 | 61 / 67 / 71, 0.54 | 67 / 72 / 82, 0.52 | **75 / 79 / 88, 0.63** | 0.7 | 0.1 |
| 448 | hash-bow@256 | phrasings | 92 / 95 / 98, 0.82 | 89 / 95 / 98, 0.72 | 67 / 72 / 82, 0.52 | **93 / 96 / 98, 0.81** | 1.2 | 0.12 |
| 448 | hash-bow@256 | fields | 78 / 84 / 88, 0.61 | 57 / 63 / 69, 0.46 | 67 / 72 / 82, 0.52 | **74 / 80 / 88, 0.62** | 0.7 | 0.12 |
| 448 | potion-base-8M@256 | question | 78 / 83 / 88, 0.64 | 80 / 86 / 92, 0.66 | 67 / 72 / 82, 0.52 | **82 / 90 / 94, 0.70** | 0.7 | 0.08 |
| 448 | potion-base-8M@256 | phrasings | 92 / 95 / 98, 0.82 | 93 / 95 / 98, 0.80 | 67 / 72 / 82, 0.52 | **95 / 97 / 98, 0.86** | 1.2 | 0.1 |
| 448 | potion-base-8M@256 | fields | 78 / 84 / 88, 0.61 | 66 / 74 / 81, 0.50 | 67 / 72 / 82, 0.52 | **85 / 90 / 92, 0.67** | 0.7 | 0.09 |

Cryptic twin (`shuttle demo cryptic`: same graph and questions, terse legacy names and coded
values, no field meanings, so `fields` adds only cryptic names), test split, n = 174:

| Templates | Embedder | Text | Full-text r@5 / 8 / 15, MRR | Vector | Graph | Hybrid (one statement) | Search ms | Build s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 75 | embeddinggemma-2@256 | question | 83 / 90 / 91, 0.70 | 92 / 96 / 98, 0.78 | 34 / 43 / 48, 0.20 | **88 / 92 / 97, 0.67** | 0.6 | 0.57 |
| 75 | embeddinggemma-2@256 | phrasings | 92 / 95 / 95, 0.83 | 97 / 98 / 99, 0.88 | 34 / 43 / 48, 0.20 | **94 / 97 / 99, 0.81** | 1.2 | 1.17 |
| 75 | embeddinggemma-2@256 | fields | 82 / 88 / 91, 0.70 | 92 / 95 / 99, 0.80 | 34 / 43 / 48, 0.20 | **89 / 92 / 98, 0.68** | 0.6 | 1.18 |
| 75 | hash-bow@256 | question | 83 / 90 / 91, 0.70 | 70 / 78 / 83, 0.59 | 34 / 43 / 48, 0.20 | **81 / 88 / 91, 0.60** | 0.6 | 0.04 |
| 75 | hash-bow@256 | phrasings | 92 / 95 / 95, 0.83 | 82 / 87 / 92, 0.66 | 34 / 43 / 48, 0.20 | **90 / 92 / 97, 0.75** | 1.1 | 0.04 |
| 75 | hash-bow@256 | fields | 82 / 88 / 91, 0.70 | 62 / 68 / 75, 0.49 | 34 / 43 / 48, 0.20 | **76 / 83 / 91, 0.58** | 0.6 | 0.03 |
| 75 | potion-base-8M@256 | question | 83 / 90 / 91, 0.70 | 74 / 79 / 86, 0.57 | 34 / 43 / 48, 0.20 | **80 / 89 / 94, 0.60** | 0.5 | 0.02 |
| 75 | potion-base-8M@256 | phrasings | 92 / 95 / 95, 0.83 | 86 / 90 / 95, 0.70 | 34 / 43 / 48, 0.20 | **93 / 96 / 98, 0.75** | 1.1 | 0.03 |
| 75 | potion-base-8M@256 | fields | 82 / 88 / 91, 0.70 | 53 / 59 / 71, 0.35 | 34 / 43 / 48, 0.20 | **72 / 79 / 92, 0.51** | 0.5 | 0.02 |
| 150 | embeddinggemma-2@256 | question | 86 / 90 / 91, 0.71 | 91 / 96 / 97, 0.77 | 26 / 36 / 46, 0.16 | **90 / 93 / 97, 0.69** | 0.7 | 0.89 |
| 150 | embeddinggemma-2@256 | phrasings | 92 / 95 / 95, 0.83 | 96 / 98 / 100, 0.88 | 26 / 36 / 46, 0.16 | **94 / 97 / 99, 0.83** | 1.2 | 1.35 |
| 150 | embeddinggemma-2@256 | fields | 86 / 88 / 91, 0.71 | 92 / 95 / 99, 0.79 | 26 / 36 / 46, 0.16 | **91 / 94 / 97, 0.69** | 0.7 | 1.42 |
| 150 | hash-bow@256 | question | 86 / 90 / 91, 0.71 | 68 / 74 / 78, 0.57 | 26 / 36 / 46, 0.16 | **78 / 86 / 89, 0.60** | 0.6 | 0.04 |
| 150 | hash-bow@256 | phrasings | 92 / 95 / 95, 0.83 | 83 / 87 / 95, 0.66 | 26 / 36 / 46, 0.16 | **89 / 91 / 97, 0.74** | 1.1 | 0.06 |
| 150 | hash-bow@256 | fields | 86 / 88 / 91, 0.71 | 53 / 63 / 68, 0.44 | 26 / 36 / 46, 0.16 | **74 / 80 / 90, 0.58** | 0.6 | 0.05 |
| 150 | potion-base-8M@256 | question | 86 / 90 / 91, 0.71 | 74 / 79 / 86, 0.56 | 26 / 36 / 46, 0.16 | **79 / 90 / 94, 0.61** | 0.6 | 0.04 |
| 150 | potion-base-8M@256 | phrasings | 92 / 95 / 95, 0.83 | 85 / 90 / 94, 0.69 | 26 / 36 / 46, 0.16 | **93 / 96 / 97, 0.77** | 1.1 | 0.05 |
| 150 | potion-base-8M@256 | fields | 86 / 88 / 91, 0.71 | 48 / 52 / 64, 0.31 | 26 / 36 / 46, 0.16 | **70 / 80 / 90, 0.51** | 0.6 | 0.04 |
| 438 | embeddinggemma-2@256 | question | 83 / 88 / 91, 0.69 | 88 / 94 / 97, 0.75 | 17 / 25 / 39, 0.09 | **88 / 94 / 96, 0.70** | 0.8 | 2.2 |
| 438 | embeddinggemma-2@256 | phrasings | 93 / 95 / 95, 0.81 | 96 / 97 / 99, 0.88 | 17 / 25 / 39, 0.09 | **94 / 97 / 98, 0.86** | 1.4 | 2.62 |
| 438 | embeddinggemma-2@256 | fields | 84 / 86 / 91, 0.69 | 91 / 92 / 98, 0.78 | 17 / 25 / 39, 0.09 | **87 / 93 / 96, 0.70** | 0.8 | 3.05 |
| 438 | hash-bow@256 | question | 83 / 88 / 91, 0.69 | 65 / 71 / 76, 0.56 | 17 / 25 / 39, 0.09 | **76 / 84 / 90, 0.59** | 0.7 | 0.11 |
| 438 | hash-bow@256 | phrasings | 93 / 95 / 95, 0.81 | 86 / 90 / 97, 0.70 | 17 / 25 / 39, 0.09 | **89 / 93 / 96, 0.77** | 1.2 | 0.12 |
| 438 | hash-bow@256 | fields | 84 / 86 / 91, 0.69 | 45 / 52 / 60, 0.39 | 17 / 25 / 39, 0.09 | **70 / 79 / 88, 0.57** | 0.7 | 0.11 |
| 438 | potion-base-8M@256 | question | 83 / 88 / 91, 0.69 | 70 / 77 / 83, 0.54 | 17 / 25 / 39, 0.09 | **78 / 88 / 94, 0.61** | 0.7 | 0.09 |
| 438 | potion-base-8M@256 | phrasings | 93 / 95 / 95, 0.81 | 83 / 87 / 95, 0.69 | 17 / 25 / 39, 0.09 | **92 / 95 / 97, 0.78** | 1.2 | 0.1 |
| 438 | potion-base-8M@256 | fields | 84 / 86 / 91, 0.69 | 39 / 46 / 51, 0.26 | 17 / 25 / 39, 0.09 | **68 / 75 / 86, 0.52** | 0.7 | 0.09 |

Timing and memory on this laptop (Apple M4 Pro, MPS), one model loaded at a time: query
embedding median 20 ms for EmbeddingGemma 2, under 0.1 ms for potion-base-8M and the hash
embedder; the hybrid statement itself 0.6 to 1.6 ms; embedding the registry 0.5 s (75
templates) to 2.1 s (448) with EmbeddingGemma and under 0.1 s with the others. Load time
4.5 to 5 s for EmbeddingGemma with weights cached (31 s the first time, including the
download) and 0.4 s for potion; resident memory +1.1 GB for EmbeddingGemma and +0.12 GB for
potion. 768 dimensions recall the same as 256 within a question or two, so 256 is used for
every embedder (one vector index dimension for all of them).

What this shows:

- **With a real model the hybrid finds the gold template almost always.** At 448 templates
  recall@15 is 94% for both models against 88% for the hash embedder; at 150, 98% against 90%.
  Every arm degrades with size (full-text 92% to 88% at k=15, the vector arm with a model 97
  to 99% down to 92 to 93%); fused, a model keeps the hybrid at 94% or better.
- **Recorded wordings help most** (97 to 98% recall@8 at every size with either model, 92 to
  96% with the hash embedder): a question resembles the questions people asked more than the
  template's single canonical wording. On the main ask path no wordings are recorded today
  (teach mode records them), so the main path uses the `question` text.
- **Field names and meanings do not help** on these questions (within a question or two either
  way on the company graph, worse with potion on the twin): stored questions are already in
  the users' words. `index_templates(text="fields")` exists but is not the default.
- **The schema-graph arm is weak on badly named schemas** (39 to 48% recall@15 on the twin)
  and pulls the fused list down a little there; the full-text arm over questions stays strong
  because the questions are in plain language.
- **EmbeddingGemma beats potion only on the twin's question text** (97% against 94% at k=15),
  not by enough to need torch on the default path.

### End to end, with decision calls

`scripts/eval.py --register per-shape --sample 120 --order registry` (seed 7: 60 gold
templates, 15 shapes held out, 12 unanswerable questions), decisions
`google/gemini-decision-1` through a disk cache, one run per row; "padded" adds schema
distractors with `--pad-to 150`. Correct counts right answers and right refusals (the summary's
`accuracy_correct`); "silently wrong" is an answer served wrong. Cost is the decision spend per
question (the match call and any parameter calls).

| Templates | Decision state | Embedder | Correct | Silently wrong | Refused (of them low confidence) | Cost per question | Median latency |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 60 | every template | - | 95 | 0 | 37 (7) | $0.00104 | 0.65 s |
| 60 | shortlist 15, fused order | embeddinggemma-2@256 * | 80 | 0 | 52 (17) | $0.00040 | 0.62 s |
| 60 | shortlist 8, fused order | embeddinggemma-2@256 * | 78 | 0 | 54 (17) | $0.00030 | 0.61 s |
| 60 | shortlist 15, registry order | embeddinggemma-2@256 * | 88 | 0 | 44 (10) | $0.00040 | 0.65 s |
| 60 | shortlist 8, registry order | embeddinggemma-2@256 | 83 | 0 | 49 (13) | $0.00030 | 0.66 s |
| 60 | shortlist 15, registry order | potion-base-8M@256 | 86 | 0 | 46 (10) | $0.00040 | 0.61 s |
| 150 (padded) | every template | - | 83 | 0 | 49 (16) | $0.00203 | 0.73 s |
| 150 (padded) | shortlist 15, registry order | embeddinggemma-2@256 | 80 | 0 | 52 (13) | $0.00038 | 0.67 s |
| 150 (padded) | shortlist 8, registry order | embeddinggemma-2@256 | 79 | 0 | 53 (10) | $0.00029 | 0.67 s |
| 150 (padded) | shortlist 15, registry order | potion-base-8M@256 | **85** | 0 | 47 (9) | **$0.00038** | 0.65 s |

\* stored texts embedded with the query prefix (the default before the dev-split check).

What this shows:

- **The shortlist no longer loses the right template; the decision model loses confidence.**
  Of the 15 questions the every-template state answered and the fused shortlist of 15 did not,
  13 were a template picked below the 0.90 floor (p = 0.45 to 0.90) or failing the result
  check, and 2 were "no template". With registry order 7 were lost; the gold template was in
  the shortlist at rank 1 to 5 for 6 of them (each picked below the floor, p = 0.57 to 0.87) and
  at rank 26 for one. This corrects the
  conclusion of the previous section, which read the losses as retrieval misses.
- **Order matters.** Handing the decision model the shortlisted templates in registry order
  rather than best-first recovered 8 (top 15) and 5 (top 8) of the lost questions. This is now
  the default (`RetrievalSettings.registry_order`; teach mode keeps the fused order it was
  measured with).
- **At 60 templates the shortlist still costs 7 to 9 correct answers** for 60% less spend.
  At 150 templates the every-template state itself drops to 83 and costs twice as much, and
  the potion shortlist of 15 matches it (85 against 83) at a fifth of the cost, with nothing
  silently wrong. EmbeddingGemma's shortlist got 80 there; its retrieval is no worse, so the
  spread between the two shortlist rows (5 questions) is the decision model's run-to-run
  variation more than the embedder's.

**Adoption rule** (correct within one point of every-template, silently wrong not higher):
fails at 60 templates (best 88 against 95), passes at 150 with potion-base-8M, top 15,
registry order (85 against 83; 0 against 0). So the shortlist stays off below
`SHUTTLE_SHORTLIST_ABOVE` = 150 and now keeps 15 templates (was 30, never measured end to end)
in registry order above it. Vectors are therefore not used on the ask path for registries of
150 or fewer templates; above that they come from potion-base-8M when the `embed` extra is
installed (else the hash embedder). What would let the shortlist run lower: a match rule that
does not depend on how many alternatives the state shows (the losses are confidence, not
recall), or a second look at the full state when the shortlisted match is under the floor.
One run per row; a second run of the same configuration was not made.

Spend for this section: OpenRouter $0.67 (decisions, cache total); no Anthropic call.

```sh
# offline recall (no key): company and cryptic twin
uv sync --extra embed --extra gemma
uv run shuttle demo cryptic --out ~/.cache/shuttle-embed/twin
uv run python scripts/retrieval_eval.py --store data/company.rl --questions data/questions.jsonl \
    --work ~/.cache/shuttle-embed/company --embedders hash,model2vec,embeddinggemma \
    --gemma-dims 256,768 --gemma-docs document --sizes natural,150,500 --split test
uv run python scripts/retrieval_eval.py --store ~/.cache/shuttle-embed/twin/erp.rl \
    --questions ~/.cache/shuttle-embed/twin/questions.jsonl --work ~/.cache/shuttle-embed/twin \
    --embedders hash,model2vec,embeddinggemma --gemma-docs document --split test
# end to end (OpenRouter key): every template, then a shortlist of 15 (repeat with --pad-to 150)
uv run python scripts/eval.py --store data/company.rl --questions data/questions.jsonl \
    --register per-shape --sample 120 --order registry --shortlist-above 0 \
    --cache ~/.cache/shuttle-embed/decisions.jsonl
SHUTTLE_EMBEDDER=model2vec uv run python scripts/eval.py --store data/company.rl \
    --questions data/questions.jsonl --register per-shape --sample 120 --order registry \
    --shortlist-above 25 --shortlist-top 15 --cache ~/.cache/shuttle-embed/decisions.jsonl
```

## Two-stage template match (2026-12-09)

The section above found that a shortlist loses answers at 60 templates because the decision
model is less sure with fewer alternatives, not because retrieval misses. This measures a
two-stage match: stage 1 asks the decision model over the hybrid shortlist (top 15, registry
order); a template chosen at p >= 0.90 is taken (the result check still runs under 0.97, as
always). Stage 2 runs only on an uncertain stage-1 choice, three ways: **all** asks again with
every servable template in the state (the one-stage behaviour, paid only when needed);
**widen** asks again with the top 40; **check** takes the stage-1 template from p >= 0.6 if its
result passes the result check at p >= 0.7 (teach mode's rule). Two variants of **all** were
added after the first three rows at 60 showed where the answers went: **+none** also falls
back on a confident "none" (a shortlist cannot show that no template fits), and **+0.97** also
falls back on a stage-1 match under 0.97 (so a stage-1 match is never only result-checked).

Same harness, questions and decision model as the table above (`scripts/eval.py --register
per-shape --sample 120 --order registry`, seed 7, 60 gold templates, 15 shapes held out, 12
unanswerable; `--pad-to 150` adds schema distractors; google/gemini-decision-1). Embedder
potion-base-8M@256 unless marked. Correct counts right answers and right refusals; silently
wrong is an answer served wrong; "stage 1" is the share whose first template choice was at
p >= 0.90 with no second choice; cost is decision spend per question (match, parameters,
result check); latency is the median per question. Rows are one run each except where noted.

| Templates | Match | Correct | Silently wrong | Refused (low confidence) | Settled in stage 1 | Cost per question | Median latency |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 60 | every template, one stage (run 1) | 95 | 0 | 37 (7) | - | $0.00104 | 0.65 s |
| 60 | every template, one stage (run 2) | 95 | 0 | 37 (7) | - | $0.00104 | 0.65 s |
| 60 | shortlist 15, one stage | 86 | 0 | 46 (10) | 89% | $0.00040 | 0.62 s |
| 60 | two-stage, all | 91 | 0 | 41 (8) | 89% | $0.00051 | 0.66 s |
| 60 | two-stage, widen to 40 | 89 | 0 | 43 (8) | 89% | $0.00047 | 0.64 s |
| 60 | two-stage, check | 90 | 0 | 42 (6) | 89% | $0.00041 | 0.63 s |
| 60 | two-stage, all +none (run 1) | **94** | 0 | 38 (8) | 63% | **$0.00078** | 0.68 s |
| 60 | two-stage, all +none (run 2) | **94** | 0 | 38 (8) | 63% | **$0.00078** | 0.81 s |
| 60 | two-stage, all +0.97 | 92 | 0 | 40 (7) | 77% | $0.00064 | 0.64 s |
| 60 | two-stage, all +none +0.97 | 95 | 0 | 37 (7) | 51% | $0.00090 | 0.68 s |
| 60 | two-stage, widen +none +0.97 | 90 | 0 | 42 (10) | 51% | $0.00072 | 0.69 s |
| 60 | two-stage, all +none, hash embedder | 95 | 0 | 37 (7) | 62% | $0.00078 | 0.76 s |
| 150 (padded) | every template, one stage | 83 | 0 | 49 (16) | - | $0.00203 | 0.73 s |
| 150 (padded) | shortlist 15, one stage | 85 | 0 | 47 (9) | 87% | $0.00038 | 0.60 s |
| 150 (padded) | two-stage, all | 89 | 0 | 43 (7) | 87% | $0.00065 | 0.67 s |
| 150 (padded) | two-stage, widen to 40 | 87 | 0 | 45 (9) | 87% | $0.00047 | 0.64 s |
| 150 (padded) | two-stage, check | 91 | 0 | 41 (3) | 87% | $0.00039 | 0.62 s |
| 150 (padded) | two-stage, all +none | **92** | 0 | 40 (7) | 62% | **$0.00116** | 0.76 s |
| 150 (padded) | two-stage, all +none +0.97 | 90 | 0 | 42 (9) | 51% | $0.00137 | 0.76 s |
| 150 (padded) | two-stage, all +none, hash embedder | 90 | 0 | 42 (9) | 55% | $0.00129 | 0.91 s |
| 60, seed 11 (other sample) | every template, one stage | 91 | 0 | 33 (7) | - | $0.00105 | 0.82 s |
| 60, seed 11 (other sample) | two-stage, all +none | 92 | 0 | 32 (6) | 66% | $0.00076 | 0.84 s |

Run-to-run noise: the second runs (a fresh response cache, 204 and 134 live calls) returned
the same choice and the same probability, to four decimals, for every one of the 120
questions, in both configurations. At this sample the decision model is deterministic for an
identical state, so the spread between rows comes from what the state shows, not from
sampling (this corrects the previous section's reading of its 5-question spread as run-to-run
variation). Latency differs between runs (0.68 against 0.81 s median).

What this shows:

- **"none" from a shortlist is the costly mistake.** Plain **all** lost 5 questions at 60
  and gained 1: three were a stage-1 "none" at p = 0.97 to 0.99 for a question every-template answered
  (the right template was not among the 15), and two were stage-1 matches at p = 0.91 and 0.96
  whose result check failed (p = 0.50, 0.53) where every-template's p > 0.97 skipped the
  check. Falling back on every "none" recovers the three (94); the remaining
  loss is the second kind, which **+0.97** recovers (95) at more cost at 60 and fewer correct
  at 150 (90).
- **At 150 templates the shortlist makes the model surer, not less sure.** Nine questions that
  every-template refused (its p = 0.52 to 0.91 among 150 lines) were matched in stage 1 at
  p = 0.93 to 1.00 from 15 lines, all correct: two-stage all +none got 92 against 83.
- **widen and check lose to all.** Widening to 40 keeps the confidence problem; check is the
  cheapest and best of the three plain fallbacks at 150 (91) but 90 at 60, and with
  "none" it has nothing to check.
- **The hash embedder passes too** (95 and 90): stage 2 covers its retrieval misses.

**Adoption rule** (correct within one point of every-template at both sizes, silently wrong
not higher, mean cost lower): two-stage **all +none** passes at 60 (94 against 95, 0 against
0, $0.00078 against $0.00104: 25% less) and at 150 (92 against 83, 0 against 0, $0.00116
against $0.00203: 43% less), with potion-base-8M and with the hash embedder; on another
sample of the same questions (seed 11, not used to choose) it got 92 against 91 at 27% less.
So it is now the default from 21 templates (`SHUTTLE_MATCH_FALLBACK=all`,
`SHUTTLE_TWO_STAGE_ABOVE=20`; `RetrievalSettings.fallback`, `fallback_on_none`,
`fallback_above`), with either embedder. The hybrid search therefore runs on the default ask
path for any registry over 20 templates, with the `embed` extra (vectors from potion-base-8M)
or without it (the hashed bag of words). `SHUTTLE_MATCH_FALLBACK=off` restores the one-stage
shortlist above `SHUTTLE_SHORTLIST_ABOVE` (150). Teach mode keeps its own one-stage search and
0.6 floor. The committed demo registry has 2 templates, so its recorded decisions are
unchanged. Caveats: the **+none** and **+0.97** variants were designed after looking at the
60-template rows of this question set; the 150 rows and the seed-11 rows were not used to
choose. 20 is a proposed threshold, not a measured one: nothing between 3 and 60 was run.

Spend for this section: OpenRouter $0.93 (decisions; three response caches); no Anthropic call.

```sh
# every template in the state (one stage), then two-stage all +none (now the default);
# repeat each with --pad-to 150; SHUTTLE_EMBEDDER=hash for the hash rows; --seed 11 for the
# other sample; a second cache file for the second runs
SHUTTLE_EMBEDDER=model2vec uv run python scripts/eval.py --store data/company.rl \
    --questions data/questions.jsonl --register per-shape --sample 120 --order registry \
    --shortlist-above 0 --cache ~/.cache/shuttle-twostage/run1.jsonl --out A60.jsonl
SHUTTLE_EMBEDDER=model2vec uv run python scripts/eval.py --store data/company.rl \
    --questions data/questions.jsonl --register per-shape --sample 120 --order registry \
    --fallback all --fallback-above 20 --fallback-on-none yes \
    --cache ~/.cache/shuttle-twostage/run1.jsonl --out F60.jsonl
# the other rows: --fallback widen | check with --fallback-on-none no (plain);
# --fallback-below 0.97; --fallback off
# --fallback off --shortlist-above 20 (one-stage shortlist); SHUTTLE_EMBEDDER=hash (--fallback-hash yes is
# the default now).
# --out writes each question's template choices ("match_calls"); the summary's "stages"
# block counts first choices at the floor and second choices.
```
