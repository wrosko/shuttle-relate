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
readings to choose from, or a refusal that names what is missing. Two writers agreeing
approves an answer; it does not prove it right (1 of 39 answers scored wrong at medium trust
in the measured cold start was truly wrong by a model's hand-check, most of the rest were
shown differently).

The expensive judgments (a query written by two independent models, a caller's choice
between readings, a correction) are stored once in a Relate memory graph and reused. On
282 test questions asked from an empty memory, 78% were answered right (required-columns
scorer) at $0.004 a question; asked again they cost $0.0003 and a median 0.02 s. Of 50
paraphrases with new values, three quarters reused a stored query, 86% of those right.

Because every decision, template, answer, piece of evidence and schema element is a node,
one path query says why an answer was given, which answers a correction affects, and what a
schema change would break. When a property is renamed, shuttle infers the rename and stops
serving the stale query. The same memory graph maps a SQLite store too, so cross-store plans
and their provenance live in one place.

The same memory serves a SQLite store: with gold templates seeded, 20 of 20 cross-store
questions were right; with nothing seeded, 13 of 20 (0 of 20 before the plan runner asked
each store's writers for a step no template covers). A repeated compound question makes about two decision calls
once the writers have added templates. Schema notes showed no measurable effect on a graph
with clear names. On a cryptic twin of the same graph (terse legacy names, coded values),
meanings drafted from the data by `shuttle describe` ($0.37 once) took shuttle from 63 to 77
right of 100, against 60 for a plain agent writing its own Cypher; each meaning is a
`Definition` node with its evidence and who set it. A cheaper writer pair (haiku twice) costs a
quarter as much per question and serves more wrong answers at medium trust. In an interim,
partial head-to-head (one run, Haiku agent, n = 70) an agent writing its own Cypher scored
88.6% at $0.0017 a question against 81.4% at $0.0154 with shuttle from empty memory.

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
  registries; `google/embeddinggemma-2` via sentence-transformers as a heavier option.
- Claude Code: used to write the code, tests and documentation.

## What is next

- Let the cross-store plan runner ask the writers for a missing step (today a cross-store
  question needs a stored template on each side: 0 of 20 right with nothing seeded).
- Keep a repeated compound question free once the writers have added templates (today the
  routing state changes and the repeat pays a decision call).
- Find wrong approved templates sooner: 39 answers scored wrong at medium trust were served
  again (most of them right but presented differently, by a model's hand-check).
- More store kinds behind the same `Target` protocol (another SQL dialect first).
- Test with questions from real users instead of generated paraphrases.

## Owner checklist

Only the owner can do these:

1. Check the OpenRouter credit before judging starts (the live measurements used most of
   the small balance).
2. Record the two-minute video by following [demo-script.md](demo-script.md).
3. Check the git history before it goes public (author names and emails of every commit).
4. Make the repository public and add the GitHub topic `relate`. Keep it public until
   2026-12-17.
5. Submit the form with the repository link, this text and the video.
