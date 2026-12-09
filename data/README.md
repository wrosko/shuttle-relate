# Demo data

**All data here is synthetic and fictional.** "Larkspur" is an invented B2B software vendor.
Every company, person, product, domain (`*.example`), incident and ticket is produced by a seeded
program (`src/shuttle/demo/`). Nothing comes from a real source, a person, or any private
dataset, and any resemblance to real entities is coincidence.

## What is committed

| File | What | Size |
| --- | --- | --- |
| `company-small.jsonl.gz` | portable dump of the small-scale graph (5,098 nodes, 9,250 relationships), with index and constraint statements and verification hashes | about 0.15 MB |
| `questions.jsonl` | 451 answerable questions with gold read-only Cypher, 75 shapes, plus 32 unanswerable ones (`answerable: false`) | about 0.33 MB |
| `SCHEMA.md` | labels, properties and relationship types | |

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
```

The same seed and scale always give the same graph (checked in `tests/test_demo.py`). "Now" is
fixed at 2026-12-01; the generator never reads the clock.

## Licence

Same as the repository.
