# MCP server

`shuttle mcp` serves one graph and one memory store to an AI agent over MCP (stdio). The agent
asks plain-language questions; shuttle answers from stored query templates or a freshly
written query, and says how much to trust each answer. Every result is a JSON object; every
error is one line.

```
uv run shuttle mcp --store GRAPH.rl --ledger MEMORY.rl [--graph NAME] [--sql [NAME=]PATH ...]
```

## Claude Code, in short

From a clone of shuttle (`S`), then from your own project's directory:

```sh
S=/path/to/your/shuttle-relate
cd "$S" && uv run shuttle try --web --no-open      # builds the data and an empty memory; Ctrl-C once the address is printed
cd /your/project
claude mcp add --scope project shuttle -- uv run --directory "$S" shuttle mcp \
  --store "$S/data/live/company.rl" --ledger "$S/data/live/company-memory.rl"
```

1. Register: the `claude mcp add` line above writes `.mcp.json` in your project.
2. Approve: start `claude` there and approve the project's server once (`/mcp` lists it).
3. Ask: `Use shuttle to answer: how many customers are on each plan tier?`
4. Look: quit Claude Code (a memory file admits one process), then
   `cd "$S" && uv run shuttle try --web --keep` opens the page on the same memory. Add
   `--port 8767` (any free port) when 8766 is busy. A hit on an item stored before the page
   opened shows no skipped-work counts: that work was done in the earlier session.

Details, keys and prompts to try: [Claude Code](#claude-code) below.

The server starts without keys. It then prints one line to stderr naming the missing
variables; the read-only tools (`schema`, `templates`, `explain`, `why`, `impact`, `drift`,
`plan`) work, and a tool call that needs a model returns a refusal naming the variable.

## Tools

The server offers 15 tools; in teach mode (the default) it also offers `run`, `remember` and
`ask_deep`, and three tools for findings, `note`, `find` and `rerun` (see
[Findings](#findings-what-an-agent-concluded-and-how)), 21 in all.

Every tool that records who acted takes an optional `caller` (the asking tools; `run`,
`remember`, `note`, `find`, `rerun`; `resolve`, `correct`, `recall`, `set_definition`). Left
empty, the MCP client's own name from `initialize` is recorded (Claude Code sends
`claude-code`), so an agent that asks and then teaches is one name on the live page and in the
explorer ("asked as ...", "taught by ..."). Only a client that gives no name falls back to the
old default: nobody for the asking tools, `anonymous` for the others. `remember` without a
`caller` credits whoever ran the query. The tool descriptions tell an agent to leave `caller`
empty unless the user gave it an id.

| Tool | Arguments | Returns | Use it when |
| --- | --- | --- | --- |
| `ask` | `question` (verbatim, as the user asked it), `caller` (optional id) | `answered` (rows, `reading`, `trust`, `path`, `reused`, `query`, `params`, `answer_id`, `blind_spots` when there is a note, see below, and `reading_for`, `reading_label`, `readings`, `other_readings` when the words have more than one stored reading, see "Readings"), `ambiguous` (`candidates`) or `refused` (`reason`, `detail`, `missing`) | You have a question about the data. Pass it exactly as asked: do not rephrase, add columns or split it; shuttle resolves names and readings itself. Check that `reading` is what the user meant. |
| `ask_compound` | `question`, `synthesize` (default false), `caller` (optional id) | `plan_id`, `steps` (each answered like `ask`), `complete`, `trust`, `model_calls`, `cost_usd` | The parts need separate lookups: a comparison, or a second lookup about what the first found. One list with several columns ("which customers are overdue, and how much does each owe?") is one `ask`. Also verbatim. A step not in memory is written by the writer models even in teach mode, so it needs `ANTHROPIC_API_KEY` and costs about $0.04 a call. |
| `resolve` | `answer_id`, `choice` ("1", "2" or "none"), `note`, `caller` (optional id) | The same object as `ask` | `ask` returned `ambiguous`: pick the candidate that matches your intent. |
| `explain` | `answer_id` | Question, status, path, trust, reading, query, template, and every decision in order | An answer looks wrong, or you need a decision id. |
| `why` | `answer_id` | Decisions with corrections, template, evidence, schema elements used, plans, `replaces` / `replaced_by` | You need everything an answer rests on. |
| `correct` | `decision_id`, `choice`, `note`, `caller` (optional id) | New decision id, affected answer ids, `dependants` (templates reached, answers served from them, plans using those answers) and each recompiled answer | A decision from `explain` was wrong. Nothing is deleted; answers resting on it are recomputed. |
| `recall` | `template_id` (an id or a unique start), `correct_with` (another stored query's id), `recompute`, `note`, `caller`, `dry_run`, `scope` (`everyone` default, `me`, `team`), `team` | Every answer that rested on one stored query, who got it, notes and second opinions; with `correct_with` and `recompute` also `corrected` and `recompute` (see below) | A stored query turns out wrong, or `ask` returned a `blind_spots` note you want to follow up. Correct it once and every agent's answers that rested on it are marked. |
| `schema` | none | Graph name, schema text, labels, relationship types | Browsing only: you do not need it before `ask`. |
| `templates` | `element` (optional) | Stored templates, or, with a label, relationship type or `Owner.property`, the templates and answers that depend on it | You want the stored queries, or what a rename would break. |
| `impact` | `element` | `element`, `templates`, `answers`, `plans`, `detail` reached by renaming or removing it | You are about to change the graph, or want the full reach including plans. |
| `drift` | `apply` (default false) | `baseline`, `changed`, `added`, `removed`, `renames`, `demoted`, `snapshot_id` | The graph may have changed. The default is a dry run that writes nothing; `apply=true` stops affected templates being served and takes a new snapshot. |
| `describe` | `apply` (default false) | Elements and model calls it would take; with `apply=true` the meanings stored, calls, cost | The store's names are terse or undocumented: draft what every label, relationship, field and coded value means from the data, once. |
| `definitions` | `name`, `value` (both optional) | Without a name: every current definition (field meanings, business terms, chosen readings) with confidence, source, who set it, `stale`, `uses`. With one: the definition, who set it and when, the templates, answers and plans resting on it, what it replaced, its evidence | You want to know how a field or term is read, who decided that, and what depends on it. |
| `set_definition` | `name`, `meaning`, `value`, `reads`, `caller` (optional id), `note`, `keep_templates` | What was replaced; demoted templates (a field) or linked elements (a term) | A drafted meaning is wrong, or you own a term ("active customer") and want every later query to read it your way. |
| `plan` | `plan_id` (optional) | With an id: its `steps`. Without: the recorded plans (id, at, kind, method, status, question, step count) | You want to see how `ask_compound` split a question, or list past plans. |

## Blind-spot notes on `ask`

When the stored query behind an answered `ask` compares a field with fixed values, shuttle
compares them with the distinct values in the data (text fields with few values only). If the
question did not itself name those values, the result gains `blind_spots`, a list of objects
with `field`, `note`, `reads` and `left_out`. For example the note
"reads 3 of 5 values of Invoice.status; leaves out refunded, void". A note can also say that a
word is read on one field while another stored query reads it on another. The key is absent
when there is no note. Nothing else in the result changes: not `trust`, not the rows. It is
computed without a model call. Check `reading` and the note against what the user meant, and
use `recall` with the `template_id` of the result to see every answer that rested on that
stored query.

## Recall and correct once

`recall` is the same as `shuttle recall` on the command line. Arguments to look at a stored
query, correct it once with another one (for example one of its `opinions`) and recompute the
answers that rested on it, with no model call:

```json
{"template_id": "3f9c2a", "correct_with": "b71e04", "recompute": true,
 "note": "status filter should include refunded", "caller": "finance-bot"}
```

What comes back (keys only): `id`, `question`, `query`, `written_by`, `trust`, `status`,
`notes`, `served` (one object per answer: `answer`, `how`, `question`, `params`, `at`,
`status`, `row_count`, `trust`, `agents`, `plans`, `recomputed_as`, `notes`, `unasked`),
`answers`, `unasked`, `affected`, `recomputed`, `agents`, `plans`, `corrected_by`, `corrects`,
`opinions` (each with `kind`, `says`, `id`, `question`, `written_by`, `field`, `hops`, `path`,
`types`, `served`; one that reads the same word on another field also has `written_for`, the
values it was first written with, `fills`, the values it would be run with here, and
`carries`). Each entry of `corrected_by` has `filled`, the values the correcting query was
run with for the recomputed answers, `cypher`, `parameters`. With `correct_with`, `corrected` (`old`, `new`,
`by`, `answers`, `dry_run`, `agents`); with `recompute`, `recompute` (`old`, `new`,
`recomputed`, `skipped`, `already`, `dry_run`). `caller` is who corrects; left empty it is
recorded as `anonymous`.

With `correct_with`, the other stored query is recorded as confirmed by `caller`, the old one is
no longer served, and every answer that rested on it is marked "answered from a since-corrected
query" by following the graph. With `recompute`, those answers are run again with the
correcting query from the values already stored; an answer whose values cannot be carried over
is listed under `skipped` with why. Nothing is deleted. `dry_run=true` reports what would
happen and writes nothing.

## Readings: one asker's, a team's, everyone's

`scope` on `recall` says whose reading a correction changes. With `"me"` the old stored query
stays everyone else's: the correcting one is kept as another reading of the same words
(`ALTERNATIVE_TO`) and `caller` as reading them that way (`(:Agent)-[:READS_AS]->(:Template)`).
`"team"` does the same for `team`, or for the team `caller` joined last. With `recompute`, only
that asker's (or team's) earlier answers are run again.

```json
{"template_id": "3f9c2a", "correct_with": "b71e04", "scope": "me", "recompute": true,
 "note": "for me, enterprise is the customer segment", "caller": "ops-agent"}
```

`corrected` then also has `scope`, `team` and `readers` (whose answers a recompute re-runs).
After that, `ask` with `caller: "ops-agent"` serves ops-agent's reading, and any other caller
gets the original, both from memory. One statement in the memory graph decides which: from the
asker, to their own reading, to their team's, to everyone's, over the family of stored queries
joined by `ALTERNATIVE_TO` or `CORRECTS` (quoted in [reference.md](reference.md), "Readings for
one asker or one team"). Such an answer carries:

| Key | Holds |
| --- | --- |
| `reading_for` | `"you"`, `"team:NAME"` or `"everyone"`: whose reading was served |
| `reading_label` | a short label for it, such as `"segment"` or `"plan tier"` |
| `readings` | every live reading of the words: `template_id`, `reading`, `held_by`, `everyone`, `served` |
| `other_readings` | readings other askers or teams hold that differ from the one served: `template_id`, `reading`, `held_by` |
| `reading_note` | only when the asker's own reading was passed over, and why |

Words with one reading carry none of these keys.

## Teach mode: the calling agent writes the query

In short:

1. The agent calls `ask` with the user's question, word for word. A hit returns rows, the reading (one sentence on how the question was understood), a trust level (high, medium or low, computed from stored evidence) and any blind-spot note.
2. A miss returns a brief: the labels the question is about, their stored field meanings, the join route between them and the nearest stored queries.
3. The agent writes one query and calls `run`. shuttle refuses anything that is not read-only.
4. The agent calls `remember`. One independent check of the result decides whether the query is served to the next agent.

For a conclusion that took several queries the agent calls `note`, and later agents `find` it
([findings.md](findings.md)). The agent writes the queries and teaches the memory; shuttle's
own model calls are the small judgments. Also served: `why`, `impact`, `recall`,
`definitions`.

`SHUTTLE_MISS` chooses what the server does when memory holds no stored query for a question:

| `SHUTTLE_MISS` | On a miss | Tools added |
| --- | --- | --- |
| `teach` (default) | `ask` returns `not_in_memory` with a brief, and the calling agent writes the query. No writer model is called. | `run`, `remember`, `ask_deep` |
| `writers` | Two LLM writers each write a query; it is approved when their results agree. | none |
| `cheap` | The same, with the cheap writer pair (the same as `SHUTTLE_WRITERS=cheap`). | none |

Teach is the default because an agent that calls shuttle can write queries itself: with a
Haiku agent it was as accurate as the writers at a sixth of the cost on first asks
([measurements](measurements.md#teach-mode)). `ask_deep` keeps the writers one call away
(the configured pair, `claude-opus-5-5` and `claude-haiku-5-5` unless `SHUTTLE_WRITERS` says
otherwise). `shuttle ask` on the command line and the explorer serve people, who cannot be
handed a brief, so they use the writers unless `--miss teach` is given. Without keys, teach
mode still hands out briefs and runs and stores queries; with no result check nothing taught
is served.

In teach mode the tools above are unchanged, and `ask` on the served graph gains one more
status. With `--sql` stores attached, teach mode applies when `target` names the graph;
routed asks, asks of another store and `ask_compound` still use the writers.

| Tool | Arguments | Returns | Use it when |
| --- | --- | --- | --- |
| `ask` | `question`, `caller` | As above, plus `not_in_memory`: `schema` (the labels the question is about, in full), `elsewhere` (every other label and relationship, names only), `join_paths` (how those labels connect, as patterns), `values` (where names and codes in the question are stored), `examples` (stored queries for nearby questions) and `next`. An answer from memory may carry `related`: stored questions that use the same fields. | Always first. |
| `run` | `query`, `params`, `question`, `caller` | `ran` (`columns`, `rows` (at most 50), `row_count`, `answer_id`) or `error` (`reason`, `detail`) | `ask` returned `not_in_memory` and you wrote a query. With `question` the run is recorded; without it nothing is written. |
| `remember` | `answer_id`, `caller` | `remembered` (`template_id`, `served`, `trust`, `trust_reasons`, `verified`, `detail`) or `not_stored` (`detail`) | The rows of a `run` are the answer you are giving. Call it once, for that run only. |
| `ask_deep` | `question`, `caller` | What `ask` returns under `writers` | You cannot write the query, or want an independent derivation. |

What happens to a query an agent teaches:

1. `run` classifies the query before running it and refuses anything that is not read-only.
   The statement timeout and the row cap apply. Values travel as parameters. The run is
   recorded with the question, the result profile, the schema elements the query uses and the
   caller (`(:Answer)-[:ASKED_BY]->(:Agent)`). Its trust is `low`.
2. `remember` turns the query into a stored template (literal values become parameters) with
   `taught` evidence. That evidence counts for nothing: an agent keeping its own query
   confirms nothing.
3. `remember` then asks the decision model one result check: do these rows answer this
   question? At 0.7 or more the template gets `verified` evidence, trust `medium`, and is
   served. Below that, or when the result has no rows (nothing to judge), it is stored at
   trust `low`, is not served, and is shown to later callers as an unverified example.
4. From then on it is a template like any other. In teach mode a match the decision model
   gives 0.6 or more is tried (the registry's own floor is 0.9) and, under 0.97, its result
   is checked before it is returned; a failed check, a contradiction, a correction or a
   schema change stops it being served. `verified` alone never makes `high`; a person's
   approval or a caller's `resolve` does.

`remember` is explicit, not automatic, because an agent often runs several queries before
it has the one it answers with, and only the agent knows which that is.

Every wording that reaches a stored query is kept as a `(:Question)-[:PHRASING_OF]->
(:Template)` link, and the search that narrows the candidates reads the wordings as well as
the query's own text, so a question asked in the words of an earlier caller finds the same
query.

What this does not protect against: the result check sees the question, the query and a
sample of rows, not the truth. A query that returns plausible rows for the wrong reason (the
wrong date field, a missing filter) can pass it and be served at `medium` to the next
caller, who sees the `reading`, the query and the trust level, and nothing else that warns
them. Measured rates are in [measurements.md](measurements.md#teach-mode).

## Findings: what an agent concluded, and how

A single query is cheap to write again. What costs an agent many steps is a conclusion that
rests on several queries. In teach mode three tools keep such a conclusion and let another
agent find it and rework it. None of them calls a chat model; `note` and `find` embed text
with the configured embedder (the local hash embedder when none is configured).

| Tool | Arguments | Returns | Use it when |
| --- | --- | --- | --- |
| `note` | `text` (the conclusion, in your words), `title`, `kind` (`finding`, `definition`, `route`, `dead_end`), `answer_ids` (from `run` or `ask`), optional `question`, `purposes` (answer id to one line), `entities` (`{label, key, name}`), `supersedes`, `caller`, `dry_run` | `noted`: `finding_id`, `rests_on` (each answer's question, query and values), `fields` (derived by following the answers to their queries), `entities`, `flow` | You reached a conclusion over several queries and a later agent should not have to work it out again. |
| `find` | `question`, optional filters `fields`, `labels`, `entities`, `agent`, `kind`, `since`, `ruled_out` (search what flows tried and ruled out); `caller`, `check` (default true), `limit` (at most 20; the first five are checked for freshness) | `found` (some finding is about the question) or `none`; each finding about it with `title`, `text`, `by`, `at`, `matched`, `word_overlap`, `on_question`, `judged` (the decision model's p, when asked), `rests_on`, `fields`, `flow`, `freshness`, and `changed` when something under it changed; `nearby`: findings returned by the search that are not about the question, title and how reached only (see [findings.md](findings.md), "Which findings are about the question") | Before a multi-step investigation. |
| `rerun` | `id` (a finding id or a flow's `plan_id`, of the server's graph), `params` (values replaced by name in every step), `replace` (a value written into the queries, swapped in every step: a whole quoted string or number, never a name, keyword or part of a longer value), `overrides` (per step: `params`, `query` or `template_id`), `from_step`, `caller`, `dry_run`. A `params` name or `replace` value that no step that runs has is an error | `reran`: per step `rows`, `row_count`, `answer_id`, `matches_recorded`, `overridden`; `plan_id` of the recorded run and `derived_from` | You want to check a finding's flow still holds, or run the same investigation with one component changed. |

What `note` stores: the text as written, who wrote it, the question it answers, and a
`RESTS_ON` relationship to each answer with the digest of the rows that answer returned. The
fields are not passed in; shuttle follows each answer to its query and the schema elements
that query reads. The caller's other recorded steps, from its first step on the finding's
question (and not before its previous finding), are kept as the finding's flow, in order: the runs the finding rests on (`support`), runs that returned
rows the agent did not cite (`explored`), and runs that returned nothing, failed or were
refused (`dead_end`). A query that fails in `run` is kept for this purpose when the caller
gave its id and a question; what `run` returns is unchanged. The flow is traced by the
`caller` id: pass the same one to `run` and `note`, or the flow holds the cited answers only.

A flow is a `Plan` with `Step` nodes, on relationship types of its own (`FLOW_FOR`,
`FLOW_STEP`), so `plan`, `plan replay` and the explorer's plan pages list what they listed
before. `rerun` runs a flow's steps again; with `dry_run` the steps are run read-only and
nothing is recorded. A step recorded as an error or a refusal is skipped unless `overrides`
changes it (`params` and `replace` do not make it run). A finding or flow of another graph than
the one being queried is refused, by `rerun` and by the freshness check.

`freshness` comes from running the queries under a finding again, read-only, with a row cap
(200, raised to the rows recorded then when those were more) and a timeout: `supported` (every
query returns the rows it returned when the finding was written), `rows_changed` (at least one
does not, including one that now returns more rows than the cap; `checks` says which) or
`cannot_check` (no digest because the recorded result was cut at the row cap, the query no
longer runs, or more than eight queries: the rest are not checked). It says whether the supporting
rows changed. It does not say the conclusion was right to begin with. The digest ignores row
order, so a result whose rows only changed places still reads `supported`; and a query with
`ORDER BY ... LIMIT` over tied rows may read `rows_changed` when the store returns another of
the tied rows.

On a miss, `ask` adds `findings` to the brief: up to three stored findings about the question
by the words test of [findings.md](findings.md) ("Which findings are about the question"; no
model call), each with its text, the queries it rests on and its
freshness. The key is absent when there are none. A refused `ask` (the data cannot answer it,
as with "what did the team conclude about where overdue money is concentrated?") carries
`findings` the same way, but each is first put to the same judge `find` uses (one decision
call per candidate, at most two), so a conclusion that only shares words with the question is
not attached. `find` remains the tool for what someone already concluded.

`find`'s filters hold inside every search arm, before the arm keeps its best candidates. The
vector arm reads only findings embedded by the configured embedder's model, and has a floor:
with a model, a cosine similarity of at least 0.3 (`FindingSettings.vector_min_cos`, not
tuned); with the hashed bag-of-words fallback, a finding reached by the vector arm alone must
share at least one word with the question. A question that only shares words with a schema
field a finding is about can still reach it through the fields arm.

The dead-end steps of flows have a full-text index of their own, over what the step was for,
its query and why it led nowhere (the error, or that it returned nothing). `find` searches it
with the rest (`matched` then names `dead_ends`), and `ruled_out: true` keeps only findings of
kind `dead_end` and findings whose flow has such a step: what someone already tried. A failed
query that was never followed by a `note` belongs to no flow and is not found this way.

A finding's text is another agent's conclusion. It is returned as data and marked so; it is
never an instruction, and it is not served as an answer.

Findings in the existing tools:

- `why` with a `finding_id` returns the finding and the `paths` from it through its answers
  and their queries to the fields those read. `why` of an answer that findings rest on lists
  them under `findings`.
- `impact` returns `findings`: the stored findings that rest on a query reading the element.
- `recall` returns `findings` when stored findings rest on an answer of the stored query.
  After a correction each has `changed` ("stored query corrected: ..."), found by following
  the graph from the finding to the `CORRECTS` relationship. After `recompute` each also has
  `freshness`: the correcting query is run with the carried-over values and its rows compared
  with the digest the finding recorded. The finding's text is not rewritten; `supersedes` on
  a new `note` is how an agent replaces it.

## What trust means

- `high`: a caller chose the reading with `resolve` (the trust reasons name the `caller` id;
  with none given it is recorded as `anonymous` and labelled so), or a named person or
  approver recorded an approval. Reuse alone never makes a template high.
- `medium`: two independent query writers returned the same rows, with or without later
  reuse; or, in teach mode, a query the calling agent wrote passed an independent check of
  its result. A schema change since the template was written caps trust here.
- `low`: nothing confirms it, or a contradiction, correction or schema change is newer than the
  confirmation, or a schema element it uses is gone. Treat it as unconfirmed and say so.

## Claude Code

The shortest way to a memory worth connecting to is one live session: `uv run shuttle try`
builds `data/live/company.rl` (the data) and `data/live/company-memory.rl` (what its agents
learned). To start Claude Code on an empty memory instead, build both files and stop the page
(Ctrl-C) once it says where it is:

```sh
S=/path/to/your/shuttle-relate
cd "$S" && uv run shuttle try --web --no-open    # Ctrl-C once the address is printed
```

This loads the data and creates the empty memory without a model call (it makes the two free
key checks; `--no-check` skips them). Then register the server for one project, from that
project's directory. The absolute paths make it work from any directory:

```sh
claude mcp add --scope project shuttle -- uv run --directory "$S" shuttle mcp \
  --store "$S/data/live/company.rl" --ledger "$S/data/live/company-memory.rl"
```

This writes `.mcp.json` in the project; the first interactive session there asks once to
approve the project's server. `/mcp` inside a `shuttle try` session prints the same line with
the paths filled in.

Keys: the server needs `OPENROUTER_API_KEY` in `.env` for its own small judgments (the
answerability check, the result check of `remember`, the findings judge). In teach mode the
agent writes the queries, so `ask`, `run` and `remember` call no Anthropic model. `ask_compound`
and `ask_deep` do: they call the writer models (`claude-opus-5-5` and `claude-haiku-5-5`), need
`ANTHROPIC_API_KEY` and cost about $0.04 a call. Prompts to try, after the ten suggested steps
of `shuttle try`:

- `Use shuttle: what did the team conclude about where the overdue money is concentrated?`
  The agent calls `ask` first. That returns a miss brief (`not_in_memory`) or a refusal; a
  refusal carries the stored conclusion under `findings` when the judge accepts it. The agent
  then calls `find`, which returns the conclusion with its steps and whether its rows still
  hold. Under Claude Code with Haiku it went `ask` (`not_in_memory`), then `find` (`found`).
- `Use shuttle to answer: how many customers are on each plan tier?` Not in memory: `ask`
  returns a brief, the agent writes the query, calls `run`, then `remember`.
- In a new conversation: `Use shuttle: how many customers do we have per plan tier?` The
  answer comes from the stored query (`ask` returns `answered`, `reused: true`).
- `Ask shuttle why it gave that answer.` The agent calls `why` with the answer id.

Step 9 of the session changed the data, so the stored query of step 1 ("who owes us money on
overdue invoices?") returns other rows than it last did. Asked now, it is answered once with
`trust: low` and is then no longer served until an agent teaches it again
([live-demo.md](live-demo.md#where-it-falls-short)).

This exact command was checked with an MCP client over stdio against the memory a session
built: it lists the tools, `ask` returned the stored answer and `find` the stored conclusion
([live-demo.md](live-demo.md#how-it-was-checked)).

Or in `.mcp.json` at the root of the shuttle repository itself, with relative paths (these
only resolve when Claude Code runs inside the shuttle repository):

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/live/company.rl",
               "--ledger", "data/live/company-memory.rl"]
    }
  }
}
```

One memory file, one process: a Relate file admits one open connection. While `shuttle try`
or `shuttle ui` holds the memory, Claude Code shows the shuttle server as failed; stop the page
first, and the other way round. To open the page on a memory an MCP client taught, quit the
client and run `uv run shuttle try --web --keep` (or `--memory FILE` for another file): plain
`--web` starts empty and moves the memory aside (to `<name>.previous.rl`). Any other pair works
the same way:
`--store data/company.rl --ledger data/ledger.rl` after `uv run shuttle demo setup` starts
from an empty memory (`data/ledger.rl` is created on first use and is git-ignored).

Without keys, start from the recorded demo's memory instead: run
`uv run shuttle demo run --workdir data/demo-run` once and pass
`--ledger data/demo-run/memory.rl`. Questions the recording asked are then answered with no
model call.

## Other MCP clients

Any client that starts a stdio server: command `uv`, args
`["run", "shuttle", "mcp", "--store", "data/company.rl", "--ledger", "data/ledger.rl"]`, working
directory the repository root, `env` optional (for example `SHUTTLE_DECIDE_BACKEND`).

Keys go in the `.env` file (see `.env.example`), never in `.mcp.json`. shuttle finds `.env`
from any working directory. Replay mode serves only judgments the memory store already holds
and needs no key: `SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay`.

The memory is one `.rl` file a team can copy. Relate's own MCP server can open it read-only:
`relate serve --mcp stdio --database data/memory.rl --read-only` (needs the `relate` binary;
shuttle does not).

## Approval

Approval is automatic and evidence-based: two query writers agreeing, the caller's choice via
`resolve`, reuse, and contradictions (which demote a template). There is no human approval
step. A person may inspect or override with the CLI (`shuttle explain`, `shuttle correct`,
`shuttle templates approve`).

## More than one store

Started with `--sql [NAME=]PATH` (repeatable), the server also answers over SQLite files,
read-only. `ask`, `ask_compound` and `schema` then accept an optional `target`: the name of
one store (`schema` lists them in `stores`). With `target` empty, `ask` asks one routing
decision and returns `store` with the outcome. When that decision says the question needs
several stores, `ask` tries each store's stored templates (most probable store first); if
none answers, it plans the question across the stores and returns `status: "planned"`,
`store: "several"` and the same fields as `ask_compound`. `ask_compound` plans across every
store and returns `joins` (the combined rows of a step fed by another step's result).
`impact` takes the same `target`. Without `--sql` every tool behaves as described above.

## Teach mode by hand

A person can play the agent from the command line (needs `OPENROUTER_API_KEY` only):

```sh
Q="Which services still list a departed engineer in the rotation?"
uv run shuttle ask "$Q" --store data/company.rl --ledger data/teach.rl --miss teach
uv run shuttle run "MATCH (e:Employee)-[:ON_CALL_FOR]->(s:Service) WHERE e.active = false \
  RETURN s.name AS service, e.name AS engineer" \
  --question "$Q" --store data/company.rl --ledger data/teach.rl --caller agent-a
uv run shuttle remember ANSWER_ID --store data/company.rl --ledger data/teach.rl
uv run shuttle ask "$Q" --store data/company.rl --ledger data/teach.rl --miss teach
```

The first `ask` prints the brief; `run` prints the answer id that `remember` takes; the last
`ask` is answered from memory.

## Trying the server without keys

Keep the demo's memory store (`uv run shuttle demo run --workdir data/demo-run`) and point
the server at it: `uv run shuttle mcp --store data/company.rl --ledger
data/demo-run/memory.rl`. The read-only tools work, and `ask` answers any question the demo
already asked from memory with no model call.
