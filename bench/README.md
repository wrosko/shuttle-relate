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
