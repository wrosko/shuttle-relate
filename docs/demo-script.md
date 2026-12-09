# Two-minute demo: shot list

One terminal, font large enough to read, window about 110 columns wide. Everything runs
offline from the recorded run, so the timing is the same every take. Before recording:

```sh
uv sync && uv run shuttle demo setup
uv run shuttle demo run > /dev/null && echo ok      # warm up; must print ok
clear
```

Run the demo once into a pager so each step can be shown on its own, and keep its memory
store for the last shots:

```sh
rm -rf data/demo-run
uv run shuttle demo run --workdir data/demo-run | less
```

In `less`, type `/== 1` then Enter to jump to step 1, and `n` for each next step.

| # | Time | On screen | Say (20 words or fewer) |
| --- | --- | --- | --- |
| 1 | 0:00 | `uv run shuttle doctor` | "shuttle answers agents' questions over a Relate graph. No keys set: this whole demo replays a recorded run." |
| 2 | 0:10 | Step 0 and step 1 of the demo output | "Empty memory. First question: two models each write a query, the rows match, so it is approved." |
| 3 | 0:25 | Step 2, the "side by side" lines | "A paraphrase about another team reuses that query. Three calls became two cheap ones, a thirtieth of the cost." |
| 4 | 0:40 | Step 3, the two readings, then "resolve" | "This one is ambiguous. Both readings come back; the agent picks one, and the choice is remembered." |
| 5 | 0:55 | Step 4 | "The graph has no salaries. Refused before any writer is paid, with the reason." |
| 6 | 1:05 | Step 5 | "A compound question becomes a plan. Both steps reuse the stored query; asked again, zero model calls." |
| 7 | 1:20 | Step 6 | "Why this answer? One path query: decisions, template, agreement evidence, schema elements, the plan that used it." |
| 8 | 1:30 | Step 7 | "Someone renames a property. Drift detects it, infers the rename, and the stale query is no longer served." |
| 9 | 1:42 | Step 8 | "A wrong decision is corrected. A path query finds both dependent answers and recomputes them. Nothing is deleted." |
| 10 | 1:52 | Step 9, the totals table | "Judgments are paid for once, kept in the graph, and reused. Every number here replays with zero model calls." |
| 11 | 1:58 | `uv run shuttle mcp --help` (or the `.mcp.json` snippet in the README) | "Agents get all of this as eleven MCP tools." |

Exact commands, in order, if you prefer separate shots to the pager:

```sh
uv run shuttle doctor
uv run shuttle demo run --workdir data/demo-run
uv run shuttle plan list --ledger data/demo-run/memory.rl
uv run shuttle templates list --ledger data/demo-run/memory.rl
uv run shuttle mcp --help
```

Numbers to quote come from the run itself (step 9): first asks 13 model calls, $0.0122, 13.5 s
of model time; the same questions again 4 calls, $0.0003, 1.2 s. They are one recorded run of
three question pairs; say "in this run", not "on average".

If a step prints "not recorded yet" or "DIVERGED", the recording no longer matches the code:
run `uv run shuttle demo record` (needs both keys) before filming.
