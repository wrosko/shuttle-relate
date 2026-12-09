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
when nothing else can. Setting both backends to `replay` serves recorded decisions from a
ledger store and needs no key.

Layout:

- `src/shuttle/contracts.py`: the frozen dataclasses every layer exchanges.
- `src/shuttle/config.py`, `cli.py`, `errors.py`: settings, the command line, typed errors.
- `src/shuttle/providers/`: the only place model APIs are called (`decide`, `generate`).
- `src/shuttle/graph/`: the only place Cypher is written (store access, schema reader, ledger).
