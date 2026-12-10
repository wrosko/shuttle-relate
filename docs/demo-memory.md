# The recorded demo memory

`data/demo/memory.jsonl.gz` (0.35 MB) is a real memory: what three named agents left behind
after answering 190 benchmark questions about the demo company. `uv run shuttle demo setup`
loads it into `data/memory.rl`; `uv run shuttle ui --demo` and `uv run shuttle demo run` open
on it with no key and no network. Nothing in it was edited afterwards, so the mistakes the
agents made are in it as they happened. The story is told around one of them.

## Without keys: replay it

```sh
uv sync && uv run shuttle demo setup     # builds the data and a recorded memory
uv run shuttle demo run                  # a recorded session, replayed in the terminal
uv run shuttle ui --demo                 # the same recording as pages: http://127.0.0.1:8765/
```

This replays what three agents left behind after 225 asks (66 stored queries, recorded, not
edited): one mistake found and corrected across 5 answers, and a field rename caught. It calls
no model and takes no questions; it is there for when you have no key. `shuttle ui --demo
--live` adds an ask box to the page. The page can also show the memory a live session built:
`uv run shuttle ui --store data/live/company.rl --ledger data/live/company-memory.rl` (after
quitting the session). `uv run shuttle demo setup` also writes `data/memory-findings.rl` with
three findings from a recorded agent run; `uv run shuttle ui --demo` shows them under More.

![The explorer's first screen on the recorded memory](landing.png)

## How it was made

Recorded on 2026-12-09 with the repository's own benchmark agent in teach mode (`bench/`,
arm `shuttle-teach`: the agent asks the memory first, and when nothing fits it writes the
query itself, runs it and teaches it). The one thing added is who asks: the questions were
dealt in turn to `support-bot`, `finance-bot` and `ops-bot`, and that name was passed as the
`caller` of every memory call.

```sh
cd bench && uv sync
export SHUTTLE_WRITERS=cheap     # multi-step questions use the cheap writer pair
uv run python ../scripts/record_demo_memory.py --set repeat \
    --memory runs/memory/demo.rl --records runs/demo-repeat.jsonl
uv run python ../scripts/record_demo_memory.py --set single --offset 120 \
    --memory runs/memory/demo.rl --records runs/demo-single.jsonl
cd .. && uv run shuttle blindspots --store data/company.rl --ledger bench/runs/memory/demo.rl
uv run shuttle store dump bench/runs/memory/demo.rl --out data/demo/memory.jsonl.gz --name memory
```

| | |
| --- | --- |
| Agent model | `claude-haiku-5-5`, effort medium |
| Judgments inside shuttle | `google/gemini-decision-1` |
| Writers for the steps of multi-step questions | `claude-haiku-5-5` twice (the `cheap` pair) |
| Questions | `bench/sets/repeat.jsonl` (120, a stream with repeats and rewordings), then `bench/sets/single.jsonl` (70) |
| Scored right by the benchmark's scorer | 104 of 120, then 64 of 70 |
| Cost | Anthropic $0.24 (agent $0.23, writers $0.01), OpenRouter $0.08 |
| Wall time | about 30 minutes |

`shuttle blindspots` makes no model call: it reads each stored query for comparisons with
fixed values and stores the values the data holds. The per-question records (`--records`)
hold raw model output and are not in the repository. A run made the same way will not
produce the same memory: the agent's queries differ from run to run. An earlier run the same
day (not shipped; it let the model choose the caller name, which left five names instead of
three) produced the same mistake described below.

## What is in it

Counts read from the memory itself; the page and the terminal show the same ones.

| | |
| --- | --- |
| Agents | 3 (finance-bot, ops-bot, support-bot) |
| Asks put to the memory | 225 (an agent sometimes asks or runs more than once for one question) |
| Answers | 242, the steps of multi-step questions included; 95 came from memory |
| Stored queries | 66, reading 95 parts of the data model |
| Stored queries with a blind-spot note | 7 |
| Refused rather than guessed | 10 different questions, 15 times |
| Nodes and relationships | 1,731 and 5,302 |

## The mistake the story follows

`support-bot` was asked "What is the ARR per product for monthly-billed Enterprise
subscriptions?" and wrote a query that reads "enterprise" as `Subscription.plan_tier`. The
benchmark's reference reads it as `Customer.segment`. The query passed its one check (it
runs and returns plausible rows), was kept, and the memory then served it four more times,
to `finance-bot` and `support-bot`: 5 answers rested on it, all 5 scored wrong.

Later `finance-bot` was asked the same kind of question about Mid-Market, which is not a
plan tier, and wrote a query that filters `Customer.segment`. That stored query takes the
segment and the billing cycle as values filled in per question: it was first written for
Mid-Market, and it can be run for any segment. From then on the memory held both readings,
two hops apart, and kept serving the first one for Enterprise.

What shuttle does with that, with no model call:

1. **Note.** `plan_tier` is compared with "enterprise", and "Enterprise" is also a value of
   `Customer.segment`, which this stored query does not read and another stored query about
   the same data does. The note is shown with every answer that rests on it.
2. **Second opinion.** The other stored query is found along the graph: two hops, through
   `Subscription.billing_cycle`, which both compare with "monthly". The two part on the
   field beside it. (The two stored queries share six parts of the data model, so there are
   six two-hop paths. shuttle shows the one through a field of the same record as the
   contested field, then by name.)
3. **Correct once.** `shuttle recall 5187b393 --correct-with 42b42626 --by data-lead
   --recompute` stops the first query being served, marks its 5 answers as answered from a
   since-corrected query and recomputes all 5 from the values already stored. Each recompute
   runs finance-bot's stored query with `Customer.segment = "Enterprise"` and
   `Subscription.billing_cycle = "monthly"`: the word the answer was asked with, moved to
   the other field. Mid-Market is only what that stored query was first written for. The
   page and the terminal print the values that were run, read back from the recorded runs.

The demo does step 3 on a copy; the shipped memory is uncorrected.

### What the correction fixed, and what it did not

Checked by hand against the benchmark's reference query, which the memory never sees:

| | Larkspur Flow | Larkspur Pulse |
| --- | --- | --- |
| Before (`plan_tier = "enterprise"`) | 2 subscriptions, ARR 92,912.40 | 2 subscriptions, ARR 116,793.60 |
| After (`segment = "Enterprise"`) | 1 subscription, ARR 83,916.00 | 1 subscription, ARR 103,488.00 |
| Reference | 1 subscription, ARR 83,916.00 | 1 subscription, ARR 103,488.00 |

So the five recomputed answers return the reference's rows. One difference remains in the
query text: the reference counts only active subscriptions and the correcting query does not
filter on status. For this question it makes no difference, because every monthly-billed
subscription of an Enterprise-segment customer in the demo data is active. For another
segment it could. The memory also holds a stored query that does filter on status ("How many
active monthly subscriptions does each product have among SMB accounts", `05ae900b`), but
recall will not use it to recompute: the old answers hold no value for its status parameter,
and shuttle does not make one up.

A second opinion is another agent's reading, not ground truth. A person or agent still
decides whether it is right, and the page says so on the correction step.

## How good the notes are

A note is a prompt to look, not a verdict. The page words it that way ("may leave out").
Checked against the benchmark's scorer, which the memory never sees:

- 7 stored queries carry a note. For 3 of them the scorer agrees that the answers were wrong
  (the one above with 5 answers; "Compare products by revenue among Enterprise customers",
  1 answer; "Which region has the most unpaid invoices", which reads 2 of 5 values of
  `Invoice.status`, 1 answer). For 3 the answers were scored right, so the note is a false
  alarm (for example "current customers" read as status active). One answered sub-questions
  the scorer does not score. So 3 of the 6 scored notes point at a real mistake.
- 7 wrong answers came straight from memory in the two runs. 4 rested on the stored query
  above. The other 3 carry no note: 2 rest on a stored query that reads "after" a date as
  `>` where the reference uses `>=`, 1 on a runbook query. A note does not see every kind of
  mistake.

## The story, in order

`uv run shuttle ui --demo` opens on it; `uv run shuttle demo run` prints the same steps and
numbers before its ten-step replay.

| # | Step | True numbers |
| --- | --- | --- |
| 0 | Landing: one sentence and five boxes | 3 agents, 225 questions, 66 stored queries |
| 1 | Reuse: an agent asks, the memory answers, and the path says why | the most reused stored query answered 18 questions from 3 agents |
| 2 | A note: one agent read a word its own way | 5 answers used it, given to 2 agents |
| 3 | The other reading: another agent read the same word differently | 2 hops away, through `Subscription.billing_cycle` |
| 4 | One correction | 5 answers marked, 5 recomputed with segment Enterprise, 0 model calls; the two readings sum to ARR 209,706 and 187,404 |
| 5 | The whole memory, as one graph | 66 stored queries, 95 of 242 answers from memory |
| 6 | A field is renamed: `Customer.name` | 20 stored queries read it, 13 past answers came from them, 20 stopped |
| 7 | Try it | live with keys; without keys the recorded questions come first |

The older seven-step story (two writers agree, reuse, why, rename, no guessing, teaching)
replays a separate ten-step recording and is under "More", as "The pipeline, step by step".
