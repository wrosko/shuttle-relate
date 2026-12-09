# Field meanings and definitions

Real schemas are badly named: `CUST_MST.amt_1`, `stat_cd = 'T'`, `REL_07`. shuttle drafts what
every label, relationship type, field and coded value means from evidence in the data, keeps
each meaning in the memory graph with its confidence, its evidence and who set it, and uses
them wherever a model reads the schema.

```sh
uv run shuttle describe --store S.rl --ledger M.rl --dry-run   # elements and calls, no spend
uv run shuttle describe --store S.rl --ledger M.rl             # draft and store (your keys)
uv run shuttle definitions list --graph S --ledger M.rl
uv run shuttle definitions show CUST_MST.stat_cd --graph S --ledger M.rl    # who set it, what rests on it
uv run shuttle definitions set CUST_MST.amt_1 "annual recurring revenue in USD" \
    --graph S --by dana --ledger M.rl                          # a wrong draft, corrected
uv run shuttle definitions set "active customer" "status A, not trial" \
    --reads CUST_MST.stat_cd --graph S --by dana --ledger M.rl # a business term
```

- **Evidence.** For each field: missing rate, distinct count, uniqueness, value format (dates,
  e-mail addresses, id patterns, money-like numbers), the common values with their shares,
  range and mean; for a coded field, what else differs between its values (which other fields
  are filled, how a number's mean moves); for a relationship, the labels it joins, how many
  nodes take part and the fan-out. A few calls to the primary writer model, some labels per
  call, instructions and schema first so later calls read them from the prompt cache.
- **In the graph.** Each meaning is a `Definition` node linked to its `SchemaElement`, to its
  evidence, to the `Caller` that set it (the describer model, or a named person or agent) and
  to the templates that rely on it. A corrected or redrafted definition `SUPERSEDES` the old
  one; nothing is deleted. `shuttle why ANSWER_ID` shows how each field behind an answer was
  read and why; `shuttle definitions show NAME` (or `impact NAME --definition`) is one path
  query for what rests on a definition and who set it. A note a person wrote outranks a
  correction, which outranks a draft.
- **Use.** Meanings are shown as quoted descriptions (never instructions) in the writers'
  cached schema prompt and in the decision model's schema; a coded value's meaning is offered
  beside the value when a parameter is filled ("trial customers" finds `T`).
- **Learning from use.** When two writers agree on a query, or a caller picks a reading, the
  fields that query used get usage evidence on their definitions (the role, the question, the
  template) and a small confidence step. Usage reaches the prompts in steps of 100 recorded
  uses (`shuttle meanings refresh` does it by hand), because the schema text is the cached part
  of every writer prompt. A named caller's choice between readings is itself stored as a
  definition of kind `reading`. Setting a field's definition demotes the templates that used
  the field, so the next ask is written again under the new meaning. `shuttle drift` marks a
  definition stale when a coded field's stored values are no longer the ones it was read from.
  Not built: a corrected *decision* does not yet adjust any definition.

Measured on a cryptic twin of the demo company: the same graph under terse legacy names, coded
enum values and a few misleading names (`shuttle demo cryptic --out DIR`; the mapping stays in
`DIR/key/` and never reaches a model). The questions stay in plain language; their gold
queries are rewritten through the mapping and every gold result is checked to equal the
original's. Same 100 test-split questions for every row, one run each, required-columns
scorer.

| Condition | Right | Served wrong | Refused or ambiguous (answerable) | Cost per question | Median latency |
| --- | --- | --- | --- | --- | --- |
| (a) Tool-loop agent writing its own Cypher (claude-haiku-5-5, raw schema, up to 25 turns) | 60 of 100 | 28 | 12 | $0.0017 | 8.1 s |
| (b) shuttle, no meanings, empty memory | 63 of 100 | 15 | 22 | $0.0058 | 5.6 s |
| (c) shuttle with drafted meanings, empty memory | 77 of 100 | 17 | 6 | $0.0094 | 5.3 s |
| (d) the same memory after that pass: asked again | 80 of 100 | 19 | 1 | $0.0016 | 0.0 s |
| (d) held-out paraphrases of the same shapes | 36 of 43 (84%) | 5 | 2 | $0.0105 | 4.5 s |
| (b) for comparison: asked again / held-out paraphrases | 68 of 100 / 26 of 43 (60%) | 15 / 8 | 17 / 9 | $0.0004 / $0.0058 | 0.0 / 5.6 s |

Drafting the 234 meanings (158 schema elements and 76 coded values) cost $0.37 once: 6 calls
to claude-opus-5-5, 100 s, the cached prefix read on 5 of them. Graded against the hidden
mapping by a model (claude-sonnet-5-5 with a written rubric; no person checked), 200 of the
225 gradable meanings were right, 19 partly right and 6 wrong; of the 141 drafted with high
confidence, 137 were right and none wrong. The wrong ones are where the data cannot tell: an
ordinal segment code read one step off, `overdue` read as "disputed", a boolean flag guessed.

What this shows and does not: drafted meanings moved shuttle from 63 to 77 right of 100 on
badly named data, and the plain agent with the same writer family and free exploration got
60. The agent averaged 3.8 turns and did not explore much. Asked again and on paraphrases the
memory with meanings stays ahead (80 and 84% against 68 and 60%), but this run cannot separate
what usage evidence added from what the drafted meanings already gave: both are in (d). Each
number is one run of a non-deterministic pipeline on synthetic data; the meanings make each
cold question dearer ($0.0094 against $0.0058: a longer schema prompt, rewritten in the cache
each time usage is consolidated), and slightly more wrong answers are served (17 against 15)
because fewer questions are refused.

To reproduce (the stores and results are not in the repository; the transform is):

```sh
uv run shuttle demo cryptic --out ~/.cache/shuttle-twin           # offline
uv run shuttle describe --store ~/.cache/shuttle-twin/erp.rl --ledger ~/.cache/shuttle-twin/memory.rl
uv run python scripts/stream.py --store ~/.cache/shuttle-twin/erp.rl \
    --questions ~/.cache/shuttle-twin/questions.jsonl --split test --sample 100 \
    --phases cold,again,paraphrase --cache-dir ~/.cache/shuttle-twin/cache \
    --ledger ~/.cache/shuttle-twin/memory.rl       # (c) and (d); a fresh ledger gives (b)
```

Five copy-paste Cypher queries over the memory graph, definitions included, are in
[docs/memory-queries.md](memory-queries.md).
