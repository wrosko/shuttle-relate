# Demo data

**All data here is synthetic and fictional, except `ntsb/` and `retail/`** (real public data:
the US National Transportation Safety Board's accident database, public domain, see
[ntsb/README.md](ntsb/README.md); and UCI Online Retail II, CC BY 4.0, see
[retail/README.md](retail/README.md)). "Larkspur" is an invented B2B software vendor.
Every company, person, product, domain (`*.example`), incident and ticket is produced by a seeded
program (`src/shuttle/demo/`). Apart from `ntsb/` and `retail/`, nothing comes from a real source, a person, or any private
dataset, and any resemblance to real entities is coincidence.

Online Retail II by Daqing Chen, UCI Machine Learning Repository (doi:10.24432/C5CG6D), CC BY 4.0. Subset converted to a graph by the shuttle project.

## What is committed

| File | What | Size |
| --- | --- | --- |
| `company-small.jsonl.gz` | portable dump of the small-scale graph (5,098 nodes, 9,250 relationships), with index and constraint statements and verification hashes | about 0.15 MB |
| `questions.jsonl` | 483 questions over 107 shapes: 451 answerable questions with gold read-only Cypher over 75 shapes, plus 32 unanswerable ones (`answerable: false`, one shape each) | about 0.33 MB |
| `finance.manifest.json` | row counts and table hashes of the SQL store `demo setup` generates (`finance.sqlite`: billing accounts, payments, daily usage and NPS responses for the same customers; 4 tables, 4,919 rows, 0.37 MB, git-ignored) | under 1 kB |
| `questions-sql.jsonl` | 45 SQL-only questions with gold SQLite SQL, 12 shapes | 24 kB |
| `questions-cross.jsonl` | 20 cross-store questions, 5 shapes: the gold graph query, the gold SQL fed with its customer ids, and the joined gold rows | 33 kB |
| `questions.required.json` | the columns each question shape must return, used by the required-columns scorer in `src/shuttle/evaluation.py` | |
| `company.schema-notes.toml` | what labels, relationship types and properties mean; attached to the schema the models see when a store of that name is opened (the shipped recording was made without it) | |
| `SCHEMA.md` | labels, properties and relationship types | |
| `demo/script.json` | the questions of the ten-step demo (`shuttle demo run`) | under 1 kB |
| `demo/decisions.jsonl`, `demo/generations.jsonl`, `demo/manifest.json` | the recorded demo run: 28 model calls, 6 of them writer calls, and the result of every step | about 38 kB |
| `demo/memory.jsonl.gz` | the recorded memory of three agents (`demo setup` loads it into `memory.rl`; see `docs/demo-memory.md`) | about 0.35 MB |
| `demo/findings.json` | three findings exported from a recorded run, replayed into `memory-findings.rl` by `demo setup` (see `docs/findings.md`) | about 10 kB |
| `ntsb/ntsb-2022.jsonl.gz` | real data: one year of the NTSB aviation accident database under its own column names (18,579 nodes, 19,505 relationships); built by `scripts/ntsb_dump.py`, see `ntsb/README.md` | about 0.54 MB |
| `retail/retail-2011-sep-nov.jsonl.gz` | real data: three months (Sep to Nov 2011) of UCI Online Retail II, a UK gift wholesaler's invoices, cancellations kept (14,608 nodes, 211,532 relationships); built by `scripts/retail_dump.py`, see `retail/README.md` | about 1.2 MB |

`.rl` stores (`data/company.rl`) are built locally and git-ignored, as are results and any other
generated files.

## Use it

```sh
uv run shuttle demo setup        # builds data/company.rl from the dump, verifies it; offline, no key
```

## How it was generated

```sh
uv run shuttle demo generate --scale small --seed 7 --out data/company.rl --force
uv run shuttle demo questions --store data/company.rl --out data/questions.jsonl
uv run shuttle store dump data/company.rl --out data/company-small.jsonl.gz --name company-small --force
uv run shuttle demo generate-sql --out data/finance.sqlite --manifest data/finance.manifest.json --force
uv run shuttle demo store-questions --store data/company.rl --sql data/finance.sqlite --out data
```

The same seed and scale always give the same graph (checked in `tests/test_demo.py`). "Now" is
fixed at 2026-12-01; the generator never reads the clock.

## The recorded demo run

`demo/` holds what replay mode needs: each model call the scenario made, with its original
cost, latency and token usage, and a manifest with the models, the settings and the facts each
step produced. Replay runs the pipeline again on a new memory store, serves every model call
from these files and compares each step with the manifest. It holds model output about the
synthetic graph only: no key, no personal data.

How the shipped recording was made (2026-12-09):

```sh
uv run shuttle demo record
```

with the schema notes on (`"schema_notes"` in `demo/script.json`) and the rewrite after the
schema change on (`"rewrite": true` under `drift`).

- All decision calls (`google/gemini-decision-1`, OpenRouter) and the 6 writer calls
  (`claude-opus-5-5` and `claude-haiku-5-5`, Anthropic) are live calls made on 2026-12-09.
  Some were served from the recording's on-disk cache: they were made, byte for byte the same
  prompts, by an earlier recording attempt the same day. Their cost and latency are those of
  the original calls.
- In the teach step the calling agent's query is scripted (`teach.query` in
  `demo/script.json`); shuttle's own part (the miss brief, the read-only run, the result
  check, the reuse) is the real pipeline.
- `--cached-writers` makes no Anthropic call: a writer prompt the cache lacks leaves its step
  marked "not recorded" rather than filled in.

To record everything afresh with your own keys (a few cents; calls are cached in
`~/.cache/shuttle-demo`, spend cap $0.50): `uv run shuttle demo record`. Record again after
any change to a prompt, a decision state or `demo/script.json`; `tests/test_demo_run.py`
replays the shipped recording and fails otherwise.

## The cryptic twin

`uv run shuttle demo cryptic --out DIR` writes the same company under terse legacy names and
coded values (`erp.rl`, `erp_fin.sqlite`), the question sets with their gold rewritten, and the
mapping in `DIR/key/answer-key.json`. Every rewritten gold query is run against both graphs and
must return the same result, or nothing is written. It is used to measure field meanings on a
badly named schema (see the README); the twin itself is not committed.

## Licence

Apache-2.0, the same as the repository (see `../LICENSE`). The synthetic data may be used
under that licence. `ntsb/` is public domain; `retail/` is CC BY 4.0, with the attribution
above.
