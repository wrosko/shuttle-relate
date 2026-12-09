# Submission text and owner's checklist

Text for the Relate by Neo4j Hackathon form, and the steps only the repository owner can
take. Every number is in [measurements.md](measurements.md) with its n and caveats.

## Tagline

The shared memory of how a company's agents query its data: what one agent works out, every
agent can reuse, and every answer comes with the path to why.

## Description (about 200 words)

A company's agents keep working out the same queries over the same data, each from scratch,
and nobody can say afterwards why an answer was given. shuttle is a memory they share, kept
in one Relate graph and served over MCP.

An agent asks a question in plain words. If memory holds a query for that kind of question,
the answer comes back in about a second with the reading used. If not, shuttle hands the
agent the part of the schema it needs, with stored field meanings and the join route. The
agent writes the query, shuttle runs it read-only, checks the result once and keeps it. The
next agent, asking in its own words, reuses it.

Because every question, query, judgment, field and definition is a node, "why this answer?"
and "what breaks if this field changes?" are single path queries. When a field is renamed,
shuttle infers the rename and stops the stale queries.

Measured with a Haiku agent on a synthetic company graph, one run each: 90.0% of 70 first
asks right, level with the same agent writing its own queries (88.6%) and above the same
agent on a sampled schema (77.1%). Asked again, 57% of answers came from memory. On a badly
named twin of the graph, stored field meanings moved 63 right of 100 to 77. A plausible
wrong query can still be taught and served; the README says where.

## How it uses Relate

- **Paths.** `why`, `impact` and "what to recompute after a correction" are each one Cypher
  statement with quantified path patterns and `SHORTEST`. Join routes handed to an agent are
  shortest paths over the schema, which is itself stored as a graph.
- **Search.** A reworded question finds its stored query through full-text, vector and
  graph arms fused by rank in one statement (top-15 recall 94 to 98% with a real embedder).
- **Definitions.** What a field or term means is a `Definition` node linked to the field,
  to its evidence and to who set it. An agent's choice between two readings is stored the
  same way.
- **Drift.** Schema snapshots are nodes; a diff finds a rename, and queries that read the
  old name are stopped by evidence, not deleted.
- **Safety.** Every query, written by a model or taught by an agent, is classified by Relate
  and must be read-only before it runs.
- **Files.** The data graph is one `.rl` file opened read-only, the memory another; the demo
  graph ships as a verified dump.

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API): every runtime judgment, stored with
  its probabilities.
- `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API): the two query writers used when
  no agent is there to write the query; `claude-opus-5-5` drafts field meanings.
- `minishlab/potion-base-8M` and `google/embeddinggemma-2` (local, optional): embeddings for
  the search over large memories.
- Claude Code: wrote the code, tests and documentation, and ran the measurements.

## What is next

- Catch a wrong taught query sooner: today one result check decides, and it judges
  plausibility, not truth.
- Raise the share of reworded questions answered from memory (about a third today).
- Take a caller name on the MCP `ask` tool, so who asked is recorded for every question.
- Test on a real company's graph with real users' questions.
- More store kinds beside Relate and SQLite.

## Owner's checklist

Only the owner can do these:

1. The first commit carries a personal email address as author; the other commits use a
   GitHub no-reply address. Rewrite that commit's author before the repository goes public,
   or accept it.
2. Delete the merged remote branches (17 besides `main` when this was written).
3. Check the OpenRouter and Anthropic credit before judging starts.
4. Record the two-minute video by following [demo-script.md](demo-script.md).
5. Make the repository public and add the GitHub topic `relate`. Keep it public through
   judging.
6. Submit the form with the repository link, this text and the video, before
   Friday 2026-12-11 18:00 PST.
