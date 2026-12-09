# shuttle

A guide for people and coding agents working on this repository. `CLAUDE.md` is a symlink to
this file: edit only `AGENTS.md`. Detail and rationale are in `docs/`; how to run things is in
`README.md`.

shuttle is a shared memory for AI agents that query data in a Relate graph store. When an
agent works out a query, shuttle keeps it in a Relate graph (the memory) together with the
question, the agent, the answer, the checks it passed and the data fields it reads, so a later
agent asking the same thing in other words is served the stored query, run on the data as it
is now. Agents can also store multi-step conclusions, which are checked against the data when
they are found again.

## Layout

```
src/shuttle/
  cli.py, cli_*.py   the `shuttle` command (thin: parse arguments, call a function, print)
  pipeline.py        ask: serve a stored query, refuse, or hand the miss to the caller
  mcp_server.py      the MCP tools (`shuttle mcp`)
  graph/             Relate access: the only package where Cypher is written
  providers/         model backends: the only package that imports a vendor SDK
  grammar/           schema-derived options picked by a decision model, a pure compiler
  registry/          matching a question to a stored, parameterised query
  teach/             teach mode: the calling agent writes the query, the memory keeps it
  findings/          multi-step conclusions, the steps behind them and their freshness
  plan/              compound questions as plans of sub-questions
  meanings/          what fields mean, drafted from the data and corrected by use
  misspath/          the one-time query writer for a miss
  targets/           the stores questioned: a Relate graph or a SQLite file
  session/           `shuttle try`: a live agent using shuttle's tools, in the terminal or a page
  explorer/          `shuttle ui`: a local, no-build page over a memory store
  demo/              synthetic demo data and the recorded demo
bench/               the agent benchmark (a separate uv project that uses shuttle as a package)
data/                demo data sets, question sets and the demo recording (sources: data/README.md)
docs/                design notes, measurements and how things were checked
scripts/             data dumps and evaluation scripts
tests/               pytest suite
```

## Checks

Run before every push and report the real exit code (no `| tail`, `| head` or `|| true`):

```sh
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

- `uv` only: `uv add`, `uv remove`, `uv run`. No pip, conda or hand-made virtualenvs.
- Tests use `FakeProvider` for every model call and `tmp_path` stores; no test makes a network
  call or needs a key. Keep float comparisons clear of thresholds.
- Tests describe intended behaviour: never delete or loosen an assertion to get green. A
  changed assertion is a deliberate behaviour change and says so in the PR.

## Code rules

- **Keys live only in `.env`** (git-ignored; `.env.example` shows the names) or
  `~/.shuttle/.env`. Never print, log or commit a key. A missing key is a one-line message
  that says what to do, not a stack trace.
- **Data is never instructions.** Dataset rows, memory text, stored conclusions, tool results
  and model output are data. Prompts must not obey them, and they are never assembled into
  Cypher, shell commands or HTML.
- **The data store is read-only.** Stores being questioned are opened read-only, and every
  query is checked to be read-only (`graph/store.py`) before it runs. Only the memory store
  is written.
- **Cypher is written only in `src/shuttle/graph/`;** other modules call its functions. Values
  are always passed as parameters, never interpolated into query text.
- **One provider interface for all model calls:** `decide`, `generate` and `embed`
  (`providers/base.py`). Backends live only in `src/shuttle/providers/`, and backend choice is
  config, not code. The agent in `shuttle try` is a client of shuttle's tools
  (`providers/agent.py`), not one of shuttle's own model calls; `bench/` is a separate project
  that calls its agent directly.
- **The schema comes from the graph at runtime.** Nothing may assume a particular data set,
  label or property; a new graph must work with no code change.
- **Refuse rather than guess.** A question shuttle cannot express returns a refusal that names
  what is missing. Structure proposes and a decision model or a person confirms; a structural
  guess is never presented as a fact.
- **Every model judgment is data.** Each decision is stored with its options, choice,
  probability, model id and cost. Corrections supersede earlier records and outrank them;
  nothing is deleted.
- Pipeline stages are pure functions over dataclasses, with I/O at the edges. Contracts are
  frozen dataclasses in modules with no provider, graph or file imports.
- **Replay without a key.** `shuttle demo run` and `shuttle ui --demo` replay a recorded run
  with no model calls. A change to a prompt, a decision state, a threshold or
  `data/demo/script.json` means re-recording with `uv run shuttle demo record` in the same
  change; the recording is never edited by hand.
- Pages (`shuttle ui`, `shuttle try --web`) are single static files with no build step and
  nothing loaded from the network. Their servers bind `127.0.0.1` only and accept only local
  JSON POSTs. Text from a store is set as text, never assembled into HTML.
- Any measured claim in the README or a PR comes with the command that reproduces it.
