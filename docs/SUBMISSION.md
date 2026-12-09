# Submission text and owner's checklist

Text for the Relate by Neo4j Hackathon form, and the steps only the repository owner can
take. Every number is in [measurements.md](measurements.md) or [demo-memory.md](demo-memory.md)
with its n and caveats.

## Tagline

Agents that learn from each other, mistakes included: a shared memory of how a company's
agents query its data, kept in one Relate graph.

## Description (about 200 words)

A company's agents keep working out the same queries over the same data, each from scratch.
When one of them reads a word the wrong way, nobody can list the answers that were wrong.

shuttle is the memory they share, kept in one Relate graph and served over MCP. An agent
asks in plain words. If the memory holds a query for that kind of question, the answer comes
back with the reading used. If not, the agent writes the query, and shuttle checks it once
and keeps it. The next agent reuses it.

Every question, answer, stored query, field and correction is a node, so the useful
questions are paths. Why this answer? Which answers rested on this stored query? Is there
another reading nearby? What breaks if this field is renamed?

The demo opens on a recorded memory: three agents, 225 asks, 66 stored queries. One agent
read "Enterprise" as a plan tier and the memory served that five times. shuttle notes it,
finds another agent's reading two hops away, and one correction recomputes all five answers
with no model call.

Measured with a Haiku agent on a synthetic company: level with a well-built plain agent on a
clean schema (59 to 61 of 70 against 62), and 77 against 60 of 100 on a badly named one.

## How it uses Relate

- **Paths.** "Why this answer?" is one quantified path statement. Join routes handed to an
  agent are `SHORTEST` paths over the schema, which is itself stored as a graph.
- **Recall.** From a stored query to every answer that rested on it and who received it:
  one statement.
- **Second opinion.** Another stored query that reads the same word or field differently is
  two hops away through a field both read.
- **Correction.** One `CORRECTS` relationship marks every answer served from the old query.
  Nothing is deleted.
- **Drift.** Schema snapshots are nodes. A diff finds a rename, and the stored queries that
  read the old name are stopped.
- **Search.** A reworded question finds its stored query through full-text, vector and graph
  arms fused by rank in one statement.
- **Safety.** Every query is classified by Relate and must be read-only before it runs.
- **One file.** The memory is a single `.rl` file. Relate's own MCP server can open it.

## AI tools used

- `google/gemini-decision-1` (OpenRouter Decisions API): every runtime judgment, stored with
  its probabilities.
- `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API): the two query writers used when
  no agent is there to write the query. Opus drafts field meanings. Haiku is the benchmark
  agent and the three recorded agents.
- `minishlab/potion-base-8M` and `google/embeddinggemma-2` (local, optional): embeddings for
  search over large memories.
- Claude Code: wrote the code, tests and documentation, and ran the measurements.

## What is next

- Notes for more kinds of mistake. Today a note sees values and words, not date boundaries
  or a missing filter.
- Let the person who corrects supply a value the old answers do not hold, so more
  corrections can be recomputed.
- Raise the share of reworded questions answered from memory (about a third today).
- Live mode with one key.
- A real company's graph and real users' questions.

## Owner's checklist

Only the owner can do these:

1. The first commit carries a personal email address as author; the other commits use a
   GitHub no-reply address. Rewrite that commit's author before the repository goes public,
   or accept it.
2. Delete the merged remote branches (24 besides `main` when this was written), among them
   `wrosko/shuttle-weave`. Some branch names carry ticket ids from a private tracker. Merged
   pull requests keep showing their branch names after the branches are gone.
3. Check the OpenRouter and Anthropic credit before judging starts.
4. Record the two-minute video by following [demo-script.md](demo-script.md).
5. Make the repository public and add the GitHub topic `relate`. Keep it public through
   2026-12-17.
6. Open the README on github.com once it is public and check that the screenshot shows.
7. Submit the form with the repository link, this text and the video, before
   Friday 2026-12-11 18:00 PST.
