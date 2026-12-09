# Submission draft

Draft text for the Relate by Neo4j Hackathon submission form, and the steps only the
repository owner can take. Every number here is in [measurements.md](measurements.md) with
its n, command and caveats.

## Tagline

Agents ask a Relate graph plain-language questions; every judgment is paid for once, kept in
a Relate memory graph with its evidence, and reused.

## Description (about 200 words)

shuttle is a query tool that a company's AI agents call over MCP. An agent asks a
plain-language question and gets back rows with the reading used and a trust level, two
readings to choose from, or a refusal that names what is missing. It never hands back a
guess.

The expensive judgments (a query written by two independent models, a caller's choice
between readings, a correction) are stored once in a Relate memory graph and reused. A
paraphrase of an earlier question is served from a stored template with two cheap decision
calls; in the recorded demo, three first asks took 13 model calls and $0.0122, and the same
three asked again took 2 calls and $0.00015.

Because every decision, template, answer, piece of evidence and schema element is a node,
one path query says why an answer was given, which answers a correction affects, and what a
schema change would break. When a property is renamed, shuttle infers the rename and stops
serving the stale query. The same memory graph maps a SQLite store too, so cross-store plans
and their provenance live in one place.

The demo runs offline in about a second from a recorded run, with no key. A read-only
explorer shows the memory graph.

## How it uses Relate

- One Relate file is the memory store: questions, decisions, templates, answers, evidence,
  plans and schema snapshots are nodes and relationships; the data graph is a second file,
  opened read-only.
- `why`, `impact`, "what to recompute after a correction" and the plan view are each one
  Cypher statement, using quantified path patterns (`-[:SUPERSEDES]->+`,
  `<-[:DEPENDS_ON]-+`, `{0,1}`), `SHORTEST 1`, `CALL (x) { ... UNION ... }` and
  `COLLECT {}` / `COUNT {}` / `EXISTS {}` subqueries.
- The schema is read at run time with `db.schema.*` procedures; labels and properties read
  from the graph travel as parameters with dynamic labels (`MATCH (x:$($label))`,
  `x[$property]`).
- Every generated query is classified with `conn.classify` and must be read-only before it
  runs.
- Schema drift: snapshots of the schema are nodes; a rename is inferred from sampled values
  and linked with `RENAMED_TO`; templates that used a removed element are demoted by evidence.
- Hybrid template search for large registries: full-text and vector `SEARCH` and a
  schema-graph source fused by reciprocal rank in one statement.
- One memory graph over several stores: a SQLite store's tables and columns are
  `SchemaElement` nodes tied to a `Target`, with `REFERENCES` and proposed `JOINS_TO` edges;
  cross-store plans record their joins as nodes.
- Portable, verified dumps (`shuttle store dump` / `load`) ship the demo graph.

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API): every runtime decision, with option
  probabilities stored.
- `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API): the two independent query
  writers; `claude-haiku-5-5` also writes sub-questions when routing fails.
- `minishlab/potion-base-8M` via `model2vec` (local, optional): embeddings for large
  registries.
- Claude Code: used to write the code, tests and documentation.

## What is next

- Finish the measurements that need the query writers: the cold start on all 282 test
  questions, held-out paraphrases, SQL written by the writers, and a cold live demo run.
- Let the writers rewrite a query after a schema change, and measure it.
- More store kinds behind the same `Target` protocol (another SQL dialect first).
- Test with questions from real users instead of generated paraphrases.

## Owner checklist

Only the owner can do these:

1. Raise the Anthropic usage limit (and check the OpenRouter credit). Then print the
   configuration and run the live commands, each once:
   - `uv run shuttle config show`
   - `uv run shuttle demo run --mode live` (cost and duration of a cold live run)
   - `uv run python scripts/stream.py --store data/company.rl --questions data/questions.jsonl --split test --cache-dir ~/.cache/shuttle-stream --out-dir results/test`
   - `uv run shuttle ask --store data/company.rl --sql data/finance.sqlite --ledger results/m.rl --target finance "Which payment method brought in the most money in March 2026?"`
   - the other items under "Waiting on live writer runs" in [measurements.md](measurements.md)

   Put each result, with its n and command, in `docs/measurements.md` and the README table,
   and remove its `TODO(measure)`.
2. Record the two-minute video by following [demo-script.md](demo-script.md).
3. Check the git history before it goes public (author names and emails of every commit).
4. Make the repository public and add the GitHub topic `relate`. Keep it public until
   2026-12-17.
5. Submit the form with the repository link, this text and the video.
