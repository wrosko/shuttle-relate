# Agent benchmark: an agent writing its own Cypher against the same agent with shuttle

This is the harness behind the agent-in-the-loop numbers in the main README and in
[docs/measurements.md](../docs/measurements.md). One LLM agent answers questions about the
synthetic company graph (`data/company.rl`). The model, prompt frame, turn cap, effort,
caching, final-answer contract and scorer are the same in every arm. Only the tool set changes:

| Arm | Tools the agent gets | `--arm` |
| --- | --- | --- |
| plain | `get_schema` (complete, from Relate's schema procedures) and `read_cypher` (one read-only query, at most 50 rows) | `plain` |
| shuttle, writers | shuttle's MCP server in process: `ask`, `resolve`, `ask_compound`, `schema`. On a miss, two LLM writers write the query. | `shuttle --mode writers` (or `cheap` for the cheap writer pair) |
| shuttle, teach | The same server in teach mode, plus `run` and `remember`. On a miss, the agent writes the query and memory keeps it. | `shuttle --mode teach` |
| shuttle, findings | The teach-mode server plus `note`, `find` and `rerun`; two phases over one memory store (see the investigation section) | `shuttle --mode findings` |
| Relate's stock MCP server | whatever `relate serve --mcp stdio --read-only` lists, passed through unchanged | `relate-mcp` (needs `RELATE_BIN`) |

The bench is a separate uv project, because the repository's rule confines vendor SDKs to
`src/shuttle/providers/` (see `AGENTS.md`). It calls the Anthropic SDK for the agent and uses
shuttle only as an installed package (a path dependency on this repository).

## Setup

```sh
uv run shuttle demo setup        # at the repository root: builds data/company.rl (offline, no key)
cd bench && uv sync
```

Environment variables:

| Variable | Needed for | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | every live run (the agent; shuttle's writers in `writers` mode) | Read from the environment, else from the file `SHUTTLE_ENV_FILE` names. Never printed. |
| `OPENROUTER_API_KEY` | shuttle arms (decision model `google/gemini-decision-1`) | Read by shuttle itself (`.env` or `SHUTTLE_ENV_FILE`, as for `shuttle mcp`). |
| `SHUTTLE_ENV_FILE` | optional | A `.env` file holding the keys. |
| `SHUTTLE_SCHEMA_NOTES` | optional | The bench sets it to `off` unless you set it; every measured run had notes off. |
| `SHUTTLE_MISS`, `SHUTTLE_WRITERS` | do not set | `--mode` sets `SHUTTLE_MISS`; `cheap` selects the cheap writer pair. |
| `RELATE_BIN` | the `relate-mcp` arm only | The path to a `relate` binary. Unset: the arm prints `skipped` and exits 0. |

Models: the agent is `claude-haiku-5-5` (`--model haiku`, default) or `claude-sonnet-5-5`
(`--model sonnet`). shuttle's writers default to `claude-opus-5-5` + `claude-haiku-5-5`; the
`cheap` pair is `claude-haiku-5-5` twice with an alternate prompt. Decisions use
`google/gemini-decision-1` through OpenRouter.

## Run

Every command first prints the resolved arm, model, set, store, memory store, output file and
an expected cost. `--dry-run` stops there, before any model call or write. Records go to
`runs/NAME.jsonl`, one line per question, and a rerun skips the ids already there. `--cap USD`
(default 2) stops a run once it has spent that much. Expected costs are one Haiku run measured
on this graph.

```sh
# A: plain agent (70 first asks: about $0.12; paraphrases: $0.12; compound: $0.08)
uv run python -m agent_bench run --arm plain --set single
uv run python -m agent_bench run --arm plain --set single2
uv run python -m agent_bench run --arm plain --set compound

# shuttle, teach mode: cold on single, then warm on its paraphrases with the same memory
# (about $0.13 + $0.11 for the agent, plus about $0.03 of OpenRouter decisions)
uv run python -m agent_bench run --arm shuttle --mode teach --set single --name teach-single
uv run python -m agent_bench run --arm shuttle --mode teach --set single2 \
    --memory runs/memory/teach-single.rl --name teach-single2

# shuttle, writers mode, prompt V2 (about $0.71 cold, $0.51 warm; Opus is most of it)
uv run python -m agent_bench run --arm shuttle --mode writers --set single --name writers-single
uv run python -m agent_bench run --arm shuttle --mode writers --set single2 \
    --memory runs/memory/writers-single.rl --name writers-single2
# the same with the cheap writer pair (about $0.18 cold) or the first prompt (--prompt v1)
uv run python -m agent_bench run --arm shuttle --mode cheap --set single --name cheap-single

# the repeat stream (120 questions in order, one memory) and the consistency set (80)
uv run python -m agent_bench run --arm plain --set repeat
uv run python -m agent_bench run --arm shuttle --mode writers --set repeat --name writers-repeat
uv run python -m agent_bench run --arm plain --set consistency --name plain-consistency-1

# Sonnet on the fixed 40-question subset and its 30 paraphrases (plain about $0.85 + $0.61)
uv run python -m agent_bench run --arm plain --set sonnet40 --model sonnet

# Relate's stock MCP server (about $0.18 on single)
RELATE_BIN=/path/to/relate uv run python -m agent_bench run --arm relate-mcp --set single

# tables and the consistency metric over any record files
uv run python -m agent_bench table runs/*.jsonl --csv runs/table.csv
uv run python -m agent_bench consistency runs/plain-consistency-*.jsonl
```

A shuttle arm stops with a one-line message when the decision backend refuses the key (HTTP 401
or 403, which is also what a key at its own spending limit returns) or the account has no
credit (402): a run that went on would measure shuttle without its decisions. Finished records
are kept and a rerun resumes. `uv run shuttle doctor --live` (repository root) asks OpenRouter
whether it accepts the key and what the key may still spend; it costs nothing.

## Question sets (`sets/`, with gold)

All sets are drawn from the company graph's questions. Gold rows were computed on the store
`shuttle demo setup` builds; `tests/test_agent_bench.py` checks that every item carries gold.

| Set | n | What |
| --- | --- | --- |
| `single` | 70 | first asks: 60 answerable over distinct shapes, 10 unanswerable |
| `single2` | 68 | later asks: 58 other wordings or values of `single` shapes, 10 unanswerable |
| `compound` | 40 | questions needing 2 to 4 lookups; scored on key facts (all must be present) |
| `repeat` | 120 | a stream in which 35 shapes recur with other values or wordings, in a fixed order |
| `consistency` | 80 | 16 definition-sensitive shapes in 5 wordings each, same values within a shape |
| `sonnet40` | 40 | the fixed Sonnet subset: 26 single, 4 unanswerable, 10 compound (seed 11) |
| `sonnet40p` | 30 | the `single2` counterparts of the `sonnet40` single questions, plus 4 unanswerable |
| `ntsb` | 30 | real public data (NTSB aviation accidents, 2022; store from `data/ntsb/`, pass `--store`): 27 answerable, 3 unanswerable |
| `ntsb2` | 10 | rewordings of `ntsb` questions, 6 with other values |
| `dev` | 12 | the questions used to check the harness; never reported |

## Scoring and metrics

`agent_bench/score.py` is the one scorer for every arm:

- a single question is right when the answer's table matches the gold rows on the required
  columns (numbers within 1e-6 relative, order-insensitive unless the question asks for an
  order; a superlative passes on the top row);
- a compound question is right when every gold key fact appears in the answer;
- an unanswerable question is right when the agent declines (`answerable: false`);
- `lenient` relaxes numbers to 0.5%.

"From memory" means shuttle answered `ask` from the registry, with no writer call and no query
of the agent's own.

Consistency: for each shape, count the distinct result sets across its wordings. An answer the
scorer accepts is the result set "gold"; any other answer is keyed by its normalised cells.

The scorer is mechanical and misses correct answers in an unexpected shape. In one hand check
(one rater) of all 40 arm disagreements and 25 random agreements, it marked 25 correct
answers wrong (14 plain, 11 shuttle) and no wrong answer right.

## Investigation set and findings

The single-question sets above measure one lookup. The investigation set measures a multi-step
task, and whether a later agent can reuse the conclusion of an earlier one. It needs shuttle's
`note`, `find` and `rerun` tools; until your shuttle build lists them, the findings arm prints
`findings tools not available in this shuttle build` (a dry run) or exits with it (a live run).
The plain and teach arms run on these sets without them.

Sets (`sets/`, generated from `agent_bench/investigation.py` by `build-investigation`):

| Set | n | What |
| --- | --- | --- |
| `investigation` | 14 | tasks an analyst would be given: churn risk, a ticket spike, single points of failure behind enterprise-plan customers, reconciling ARR with peak ARR and invoiced revenue, on-call load against incidents, overdue invoices, missing postmortems, deployment-caused incidents, support load per product, ARR contraction, renewals without auto-renew, churned customers, account manager coverage, support speed. Each has 4 to 6 rubric facts (65 in all). |
| `investigation_followon` | 42 | three per task: `reworded` (same rubric as the parent), `adjacent` (a narrower question, 2 to 3 facts, at least one shared with the parent), `changed` (one component changed: another segment, month, plan tier, severity, product or window; its own gold) |

A rubric fact is one plain sentence with the specific values, the read-only Cypher that derives
it, its parameters and the value it returned on the store `shuttle demo setup` builds. Questions
state the definition they need (for example what counts as "at risk"), so a fact is a name, a
count or an amount, not an opinion. `python -m agent_bench gold` re-runs every statement and
exits 1 on any difference.

```sh
uv run python -m agent_bench gold                  # 226 facts, both sets, no model call
uv run python -m agent_bench build-investigation --dry-run

# A: plain. B: teach, follow-ons with the memory of the parent run. Same model, same turn cap (40).
uv run python -m agent_bench run --arm plain --set investigation --name plain-inv
uv run python -m agent_bench run --arm plain --set investigation_followon --name plain-inv-fo
uv run python -m agent_bench run --arm shuttle --mode teach --set investigation --name teach-inv
uv run python -m agent_bench run --arm shuttle --mode teach --set investigation_followon \
    --memory runs/memory/teach-inv.rl --name teach-inv-fo

# C: findings. Phase 1 (caller analyst-a) investigates and notes; phase 2 (caller analyst-b)
# gets the follow-ons. Phase 2 starts from a copy of phase 1's memory (runs/memory/NAME-p1.rl).
uv run python -m agent_bench run --arm shuttle --mode findings --set investigation --name findings
uv run python -m agent_bench run --arm shuttle --mode findings --set investigation --name findings \
    --phase 2 --types reworded,adjacent,changed         # phase 2 alone, after phase 1

# C with the stale-finding probe: phase 2 against a changed copy of the store
uv run python -m agent_bench run --arm shuttle --mode findings --set investigation --name findings \
    --phase 2 --stale

# score, hand-check, report
uv run python -m agent_bench judge runs/plain-inv.jsonl runs/findings-p1.jsonl runs/findings-p2.jsonl --cap 2
uv run python -m agent_bench sample-judgments runs/*inv*.jsonl runs/findings-p*.jsonl --n 30 --seed 7
uv run python -m agent_bench agreement runs/judge-sample.csv     # after filling the human column
uv run python -m agent_bench table runs/plain-inv.jsonl runs/findings-p1.jsonl runs/findings-p2.jsonl \
    runs/findings-p2-stale.jsonl --csv summary/investigation.csv
```

Every command prints the arm, model, set, stores, records and an expected cost first; `--dry-run`
stops there and `--cap USD` stops a run. The expected costs printed for these sets are rough;
measured costs are in the table below. Record files are named after `--name` (`NAME.jsonl`;
the findings arm writes `NAME-p1.jsonl`, `NAME-p2.jsonl` and `NAME-p2-stale.jsonl`), and the
stale probe copies the store to `runs/stores/NAME-stale/` keeping its file name, because the
graph is named after the file and findings are looked up by graph.

How the arms differ. Model, effort, caching, the turn cap (`INVESTIGATION_MAX_TURNS`, 40),
`submit_answer` and the judge are the same in every arm, and every arm's system prompt ends with
the same short note asking for every supporting value. The findings arm has its own prompts
(`SYSTEM_FINDINGS_INVESTIGATOR`, `SYSTEM_FINDINGS_REUSE`): phase 1 is told to investigate with
`run` and a `question` (so runs are recorded), then call `note` once with the conclusion and the
`answer_ids` it relied on; phase 2 is told to call `find` first, read the freshness status and
the flow, reuse the flow (`run` the steps again, or `rerun` with an override for a changed
component) when it fits, and investigate from scratch when it does not. Tool names, descriptions
and schemas come from the server; the runner only adds the `caller` id. Phase 2 has no `note`.
In phase 1 a first `submit_answer` with no successful `note` before it is answered once with
"call note first" (counted as `reminders` in the record); a second submit is accepted as it is.

Scoring. The final answer is free text. The judge (`judge.py`) asks `claude-haiku-5-5` one
strict yes/no question per rubric fact, instructions first with a cache marker. Before that, a
deterministic check marks a fact present when every name, id or decimal amount of its gold value
occurs in the answer, key facts or table; bare small integers never take that path. Each
judgment in the run record says `source: string` or `model`. A task is right when every fact is.

Reports (`table`): per arm and phase the tasks, facts right over total, tasks with all facts right,
mean tool calls, turns and cost per task (agent plus shuttle), mean and median wall time. For
phase 2 it adds, from the recorded tool calls: `find` called (and first), a finding returned, the
finding noted for the parent task on top or anywhere in the results, the search arms that matched
it, the freshness status shown, `rerun` called, the flow's queries re-run through `run`, flow
reused against started over. The runner records the finding id of each phase 1 note
(`finding_id`) and phase 2 compares against it (`parent_finding_id`).

Stale probe (`stale.py`). Five documented updates are applied to a copy of the store (never to
`data/company.rl`): close Nettle Holdings Summit's two unresolved tickets (U1), mark Willow Works
Prime's overdue invoice paid (U2), record deployment DEP-000826 as succeeded instead of rolled
back (U3), add a second on-call engineer for courier-worker (U4), set one subscription of Kelpie
Mutual North to auto-renew (U5). They change the gold of follow-ons of I01, I02, I03, I04, I05,
I06, I08 and I11. I07, I09, I10, I12, I13 and I14 are not affected, so a flag raised on
their findings would be a false alarm. Follow-on gold is recomputed on the copy. The probe table lists,
per affected follow-on, whether the parent's finding was returned, its freshness status, whether
`rows_changed` was raised, whether the answer states an old value (judged with the old fact text)
and whether it was misled: an old value stated and the new value of that fact missing. An answer
that gives the new value and says what it used to be is not misled.

Caveats:

- One synthetic graph; Haiku arms A and C were run twice, everything else once. With 14 tasks,
  differences of a few facts are noise.
- The judge is a model. 30 of its judgments (15 present, 15 absent) were read blind by the
  Claude Code session that built this, not by a person: 29 agreed, and the judge was right on
  the other. `sample-judgments` and `agreement` are there for a check by a person.
- The judge thinks before its one word. With a small output limit most verdicts came back
  empty and counted as wrong; the limit is now 2048 tokens and an empty verdict is asked again
  up to three times.
- The rubric facts depend on the definitions stated in each question. An answer that picks
  another reasonable definition misses facts and is not wrong in every sense.
- `adjacent` and `changed` follow-ons share some values with their parent, so reuse can score
  well by luck; the per-fact view in the run records shows which facts were shared.
- Phase 2 sees the findings of every parent task, not only its own, which is the point of `find`,
  but it means a wrong match is possible and is counted (`right finding`).
- The findings arm also lists the teach tools (`ask`, `resolve`, `ask_compound`, `remember`); the
  prompts tell the agent to use `run`. `ask` still costs OpenRouter decisions, counted as shuttle cost.

### Investigation results

Run on 2026-12-09 and 10 with the code as committed, except where noted. Facts right over facts
asked, means per task; cost is the agent's tokens plus shuttle's recorded model calls.

| model, arm | tasks | facts right | tool calls | turns | USD per task | wall s |
| --- | --- | --- | --- | --- | --- | --- |
| Haiku, A plain, parents (2 runs) | 28 | 114/130 (88%) | 5.9 | 4.3 | 0.0026 | 12.4 |
| Haiku, B teach, parents | 14 | 55/65 (85%) | 2.6 | 3.2 | 0.0176 | 22.9 |
| Haiku, C phase 1 (2 runs) | 28 | 116/130 (89%) | 5.5 | 5.0 | 0.0041 | 18.3 |
| Haiku, A plain, follow-ons (2 runs) | 84 | 279/322 (87%) | 5.3 | 4.4 | 0.0022 | 11.2 |
| Haiku, B teach, follow-ons | 42 | 132/161 (82%) | 3.5 | 3.9 | 0.0082 | 17.1 |
| Haiku, C phase 2 (2 runs) | 84 | 295/322 (92%) | 4.1 | 3.1 | 0.0044 | 11.0 |
| Haiku, C phase 2 on the changed store (2 runs) | 84 | 300/322 (93%) | 4.7 | 3.4 | 0.0047 | 12.0 |
| Sonnet, A plain, parents | 14 | 59/65 (91%) | 4.9 | 4.4 | 0.0320 | 11.8 |
| Sonnet, C phase 1 | 14 | 56/65 (86%) | 4.9 | 5.7 | 0.0613 | 20.7 |
| Sonnet, A plain, follow-ons | 42 | 131/161 (81%) | 4.6 | 4.1 | 0.0276 | 10.1 |
| Sonnet, C phase 2 | 42 | 139/161 (86%) | 2.8 | 2.9 | 0.0502 | 9.2 |

With findings, follow-ons had 5 points more facts right and took fewer tool calls, at about
twice the cost per task. `rerun` was called in 1 of 84 Haiku follow-ons and 4 of 42 Sonnet
ones; in four of five the agent read the finding and wrote its own queries. On the changed
store every stored finding whose answers changed read `rows_changed`, and no answer gave an old
value without the new one. The reading of these figures, what was tuned on which tasks and the
limits are in [`docs/findings.md`](../docs/findings.md). Tables: `summary/investigation.csv`
(this table per run group), `summary/investigation-phase2-haiku.csv` and
`summary/investigation-phase2-sonnet.csv` (how phase 2 used findings, by follow-on type),
`summary/investigation-stale.csv` (the stale probe per affected follow-on).

What is not in the tables: the first Haiku phase 2 runs, made before the ranking weights of
`find` were changed (297/322 facts right, right finding on top 39 of 84 against 78 of 84
after); a first stale probe that was invalid because the store copy had another graph name, so
`find` returned nothing; and a first Sonnet findings run in which the agent called `note` in 4
of 14 tasks, before the reminder existed. Spend for everything, discarded runs included: about
$10 on the Anthropic API ($7.30 of it Sonnet agents, $0.30 the judge) and $0.08 on OpenRouter.

## Results

`summary/results.csv` holds one row per condition with n, strict and lenient accuracy, turns,
tool calls, agent and shuttle cost per question, latency p50 and p95, failures, cache-read
share and answers from memory. `summary/consistency.csv` holds the consistency metric and
`summary/bench-runs.csv` the runs made with this code as committed. The conditions in
`results.csv` were recorded with this loop before it moved into the repository, against shuttle
at an earlier commit (before teach mode). Their prompts, tools, scorer and sets are the ones
here. The MCP tool descriptions have changed since: `ask` now tells the agent to pass questions
verbatim. Re-running a writers row today therefore measures the current build, not the
recorded one.

Caveats:

- Each condition was run once. The agent and shuttle are not deterministic; differences of one
  or two questions in 70 are noise.
- The graph is synthetic, and so is every question.
- Only the agent's tokens and shuttle's recorded model calls are costed; Relate's query time is
  in the latency.
- The Relate MCP arm depends on the binary's version (rows recorded with relate-mcp 1.6.0).
