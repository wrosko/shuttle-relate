# shuttle

shuttle lets a company's AI agents ask plain-language questions of a
[Relate](https://relatedb.ai) graph over MCP, and get one of three things back: rows with the
reading used and a trust level; two readings to choose from; or a refusal that says what is
missing. It is for teams whose agents ask the same kinds of questions again and again, and
who must not be handed a guessed answer.

The idea: every expensive judgment (a written query, a choice between readings, a correction)
is paid for once, stored in one Relate memory graph, and reused cheaply. The memory graph also
holds the evidence behind each stored query, so shuttle can say why an answer was given, and
what a schema change would break.

An entry for the Relate by Neo4j Hackathon. Licensed under Apache-2.0.

Three words used throughout:

- A **template** is a stored, parameterised query with the question it answers. The
  **registry** is the set of templates.
- The **memory store** is the one Relate file (`.rl`) that holds templates, decisions,
  answers, evidence and plans. The code and the `--ledger` option call it the ledger.
- **Trust** is `high`, `medium` or `low`, computed from the stored evidence each time an
  answer is served (see [Trust](#trust)).

## Quick start (offline, no key)

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Python 3.12 and every
dependency, Relate included (`relate-db` from PyPI), are installed by `uv sync`.

```sh
git clone https://github.com/wrosko/shuttle && cd shuttle
uv sync                        # a few seconds once the packages are downloaded
uv run shuttle demo setup      # builds data/company.rl and data/finance.sqlite, verified (about 2 s)
uv run shuttle demo run        # the nine-step demo, replayed from a recorded run (about 1 s)
uv run shuttle doctor          # which keys are set (never their values), demo store, recording
```

`demo run` makes no network call and needs no key. It runs the real pipeline on a synthetic
company graph (5,098 nodes) against a new, empty memory store. Every model call is served
from a recording in `data/demo/` (16 decision calls and 6 writer calls, recorded live with
schema notes on, with their original cost and latency). Each step is compared with the recorded result; a difference, or a call the
recording lacks, is printed and the command exits non-zero. `--json` prints the run as one
JSON object; `--workdir DIR` keeps the memory store so you can look at it.

What the nine steps show:

| Step | What happens |
| --- | --- |
| 1 | A first-time question. No stored query fits, so two independent writers each write one. Their results match, so the answer is served at trust `medium` and the query is stored as a template. |
| 2 | A paraphrase with another value. Served from the stored template: no writer call. Cost and model time are shown beside step 1. |
| 3 | An ambiguous question. The writers read it differently, so both readings come back. The calling agent picks one with `resolve`. Asked again, it is served from the registry at trust `high`. |
| 4 | A question the graph cannot answer. Refused before any writer is paid, with the reason. |
| 5 | A compound question. Split into a plan whose steps are answered from the stored template. Asked again here, it makes no model call because the registry has not changed; in the measured run with writers adding templates, a repeated compound question made about two decision calls. |
| 6 | `why` for one answer: its decisions, template, evidence, schema elements and plans, from one path query. |
| 7 | A property is renamed on a copy of the graph. `drift` detects it, infers the rename from sampled values and demotes the template that used it. The earlier question is then refused instead of served stale; asked with the writers on, they write a new query on the renamed property. |
| 8 | One decision is corrected. A path query finds the two past answers that rested on it, and both are recomputed with no model call. Nothing is deleted. |
| 9 | Totals for first asks against repeats, and a replay of the whole memory store with zero model calls. |

In the recorded run the three first asks took 13 model calls, $0.0135 and 13.6 s of model
time. Asked again, the same three took 3 model calls, $0.00023 and 0.9 s. This is one run of
three question pairs chosen for the demo: an illustration, not a benchmark. Reproduce it with
`uv run shuttle demo run` (step 9 prints the table).

## Explore the memory graph

Live, with your own keys (`OPENROUTER_API_KEY` and `ANTHROPIC_API_KEY` in `.env`):

```sh
uv run shuttle ui --demo --live                       # the demo graph, starting from an empty memory
uv run shuttle ui --store graph.rl --ledger memory.rl # any Relate graph; add --sql for a SQL store
```

The page opens on an ask box with a few questions drawn from the loaded graph's own schema.
Type a question and watch it being worked out: the steps as they happen, the rows, the query,
the time and model cost of that ask, and the new stored query appearing in memory. Ask
something similar and it is answered from memory, with its time and cost beside the first
ask. Asks run one at a time through the same pipeline as `shuttle ask`; the data graph is
opened read-only and only the memory store is written. A session stops asking at a spend cap
(`--spend-cap`, default $1.00), shown on the page.

Offline, with no key:

```sh
uv run shuttle ui --demo
```

This replays the recorded demo into a temporary memory store and opens the same page,
read-only, on a short guided story: a question worked out once, the next one answered from
memory, what happens when a question could mean two things, why an answer was given, what
depends on a field, and what shuttle did when that field was renamed. Every number on the
page is read from the loaded memory store. Each picture has the Cypher statement behind it
one click away, and "Relate names" switches the labels to the graph's own node labels and
relationship types. Without keys the ask box is off and says which variables are missing.

The explorer is one static page served by the Python standard library on `127.0.0.1` only:
no build step, no network, nothing fetched from outside. Ctrl-C stops it. `--no-open` skips
opening a browser; `--dry-run` prints what would be served.

![The explorer's second story step: a similar question answered from memory](docs/explorer.png)

## Use it from an agent (MCP)

`shuttle mcp` serves fourteen tools over stdio: `ask`, `ask_compound`, `resolve`, `explain`,
`why`, `correct`, `schema`, `templates`, `impact`, `drift` (a dry run unless told to apply),
`plan`, and for field meanings `describe` (a dry run unless told to apply), `definitions` and
`set_definition`; and, in teach mode (the default), `run`, `remember` and `ask_deep`. The
server starts without keys. Without keys, the read-only tools work and the
tools that need a model return a refusal that names the missing variable.

To try it without keys, keep the demo's memory store and point the server at it. For Claude
Code, run this once:

```sh
uv run shuttle demo run --workdir data/demo-run
```

then put this in `.mcp.json` at the repository root:

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/company.rl",
               "--ledger", "data/demo-run/memory.rl"]
    }
  }
}
```

An agent can then call `schema`, `templates`, `plan`, `why` and `impact`, and `ask` any
question the demo already asked (for example "Break down the active Support Tier 1 team by
role."), which is served from the memory store with no model call. With your keys in `.env`,
the same server answers new questions. For a fresh memory store, use
`--ledger data/ledger.rl` (created on first use). Add `--sql data/finance.sqlite` to serve
the SQL store as well (see [More than one store](#more-than-one-store)).

The tool table, what each returns and a generic stdio configuration are in
[docs/mcp.md](docs/mcp.md).

## Agents teach the memory

An agent that calls shuttle can already write queries. So by default the MCP server does not
pay a second pair of models to write one on a miss (`SHUTTLE_MISS=teach`):

1. `ask` looks the question up in memory. A hit returns rows in one call. A miss returns
   `not_in_memory` with a brief instead of the whole schema: the labels the question is about
   in full (with stored field meanings), every other label by name, how those labels join
   (found with one `SHORTEST` path statement over the schema held as a graph in memory), where
   the names and codes in the question are stored, and the nearest stored queries as examples.
2. The agent writes one query and calls `run`. The query is untrusted input: it is classified
   and refused unless read-only, and runs under the statement timeout and row cap. The run is
   recorded with the question, the schema elements it uses and the agent that wrote it.
3. The agent calls `remember` for the run it answers with. The query becomes a stored
   template. An agent keeping its own query confirms nothing, so one independent check of
   the result (the decision model) decides: passed, it is served at trust `medium`; failed,
   or no rows to judge, it is kept as an unverified example and not served.
4. The next agent that asks this kind of question, in its own words, gets the answer from
   memory. Every wording that reached a stored query is kept as a node linked to it and is
   searched with the query text. An answer from memory also names related stored questions
   (those that use the same fields).

```sh
# the same flow by hand (a person can play the agent)
uv run shuttle ask "Which services still list a departed engineer in the rotation?" \
  --store data/company.rl --ledger data/teach.rl --miss teach
uv run shuttle run "MATCH (e:Employee)-[:ON_CALL_FOR]->(s:Service) WHERE e.active = false \
  RETURN s.name AS service, e.name AS engineer" \
  --question "Which services still list a departed engineer in the rotation?" \
  --store data/company.rl --ledger data/teach.rl --caller me
uv run shuttle remember ANSWER_ID --store data/company.rl --ledger data/teach.rl
```

Measured with a Haiku agent on 70 questions and an empty memory (one run each; table in
[Measured results](#measured-results)): the agent with shuttle in teach mode was as accurate
as the same agent writing Cypher alone (63 against 62 right) at the same cost and latency on
first asks, and cheaper and faster on later asks in proportion to how many came from memory
($0.0011 against $0.0017 per question when the same questions were asked again).
The two-writer path remains as `SHUTTLE_MISS=writers` (or `cheap`), as the `ask_deep` tool
in teach mode, and as the path `shuttle ask` and the explorer use, where no agent is there to
write the query. What an agent can and cannot get past the check is in
[Limitations](#limitations).

## Run it live with your own keys

```sh
cp .env.example .env           # then fill in the keys
uv run shuttle doctor          # each key should read "set"
uv run shuttle demo run --mode live
```

| What | Provider | Model id | Variable (in `.env` at the repository root) |
| --- | --- | --- | --- |
| Decisions: which template, which parameter values, can the graph answer this, does the result answer the question, which store, how a compound question splits | OpenRouter Decisions API | `google/gemini-decision-1` | `OPENROUTER_API_KEY` |
| Query writers, called only when no stored template answers | Anthropic API | `claude-opus-5-5` and, independently, `claude-haiku-5-5` | `ANTHROPIC_API_KEY` |

A cheaper writer pair is one setting away: `SHUTTLE_WRITERS=cheap` uses `claude-haiku-5-5`
twice, the second call with reworded instructions. Measured on the same 150 cold-start
questions (one run each): $0.0011 against $0.0047 per question, 111 against 119 right, and 26
against 14 answers scored wrong at medium trust, because one model agreeing with itself is
weaker evidence than two models agreeing. The default pair stays the default.

shuttle finds `.env` from any working directory. `SHUTTLE_ENV_FILE` points at a file
elsewhere, and `~/.shuttle/.env` also works. Live mode prints the resolved configuration
first. A missing key is one line that names the variable.

Expected cost. A question the registry answers costs one to three decision calls; measured
means were $0.00016 to $0.00061 per question (see [Measured results](#measured-results)). A
first-time question that the writers answer cost about $0.0055 in the demo, and $0.0080 on
average over the 96 writer-answered questions of the measured cold start. A live demo run from
a fresh clone made 23 model calls and cost $0.0211 in 24 s, with the Anthropic prompt cache
still warm from a recording minutes earlier; cold, the same calls cost $0.0599, most of it one
prompt-cache write per writer model.

Live output differs from the recording wherever a model answers differently. The step that
expects an ambiguous question fails plainly if the writers happen to agree.

With only `OPENROUTER_API_KEY`, everything that needs no writer works live: the registry path,
refusals, store routing, compound questions over stored templates, and the two-store
measurement script. `uv run shuttle demo record` runs the scenario live and rewrites
`data/demo/`. Its calls go through an on-disk cache outside the repository
(`~/.cache/shuttle-demo`, spend cap $0.50), so recording again is free for calls already made.

## How shuttle uses Relate

Relate is used directly, with no generic graph interface. All Cypher is in
`src/shuttle/graph/`, and every value travels as a parameter.

| Relate feature | Where | What shuttle does with it |
| --- | --- | --- |
| Full-text and vector search fused in one statement | `graph/retrieval.py` (`hybrid_shortlist`) | `SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k)`, `SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k)` and a full-text search over schema elements, combined by reciprocal rank in one query, with the servable filter applied before each `LIMIT` |
| Quantified path patterns | `graph/provenance.py`, `graph/drift.py` | `-[:SUPERSEDES]->+` (correction chains), `<-[:PROPERTY_OF]-{0,1}` (a label reaches its properties' templates), `-[:RECOMPILED_FROM]->+`, `<-[:DEPENDS_ON]-+` (downstream plan steps), `SHORTEST 1` from an answer to a schema element, `{1,4}` for the trail as a subgraph |
| `CALL (x) { ... }` subqueries | `graph/provenance.py`, `graph/drift.py`, `graph/plans.py` | `CALL (e) { ... UNION ... }` joins the two ways an element reaches an answer; `CALL (owner, property) { ... }` samples values per property |
| `COLLECT {}`, `COUNT {}`, `EXISTS {}` | `graph/provenance.py` (`why`), `graph/drift.py`, `graph/ledger.py`, `graph/plans.py` | one row per answer with its decisions, evidence and schema elements; `COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) }`; `WHERE NOT EXISTS { (:Answer)-[:RECOMPILED_FROM]->(a) }` |
| Schema procedures | `graph/schema.py`, `graph/drift.py` | `db.schema.nodeTypeProperties()`, `db.schema.relTypeProperties()`, `db.schema.visualization()`, `db.labels()`, `db.relationshipTypes()`: the schema is read at run time; nothing is hard-coded |
| Dynamic labels and properties | `graph/schema.py`, `graph/values.py`, `graph/drift.py`, `graph/demo_change.py` | `MATCH (x:$($label))`, `x[$property]`, `SET n[$new] = n[$old]`: names read from the graph travel as parameters, never as query text |
| Read-only classification before any generated query runs | `graph/store.py` (`check_read_only`, `run_query`) | `conn.classify(query, params).query_type` must be `"r"`; a write or schema change is refused before it runs |
| Single-file stores | `graph/store.py`, `graph/ledger.py` | the data graph is one `.rl` file opened read-only; the memory store is another |
| Portable dumps | `graph/dumpio.py` (`shuttle store dump` / `load`) | a gzip of JSON lines with index and constraint statements and id-independent content hashes; `demo setup` loads and verifies one |
| One memory graph over several stores | `graph/targets.py`, `graph/plans.py`, `graph/provenance.py` | `(:SchemaElement)-[:IN_TARGET]->(:Target)`, `REFERENCES` for SQL foreign keys, proposed `JOINS_TO` edges between a SQL column and a graph property, `(:Plan)-[:HAS_JOIN]->(:Join)-[:ON_KEY]->(:SchemaElement)`; `impact` and `why` are the same path queries for either store |
| The schema as a graph, and shortest paths over it | `graph/teach.py` (`map_schema`, `join_paths`) | labels are `(:SchemaElement)` nodes joined by `JOINS` edges that carry the relationship type and its direction; `MATCH p = SHORTEST 1 (a)-[:JOINS]-{1,4}(b)` finds how two labels connect, and the miss brief returns it as a Cypher pattern for the agent to use |
| Search over every wording of a stored query, in one statement | `graph/teach.py` (`search_templates`, `related`) | five arms fused by reciprocal rank: full-text and vector search over templates, the same two over `(:Question)-[:PHRASING_OF]->(:Template)` wordings, and the schema-element route; related stored questions are the templates that share `USES` elements, ranked by overlap |
| Who taught what | `graph/teach.py` (`link_run`, `taught`) | `(:Answer)-[:ASKED_BY]->(:Agent)`, `(:Query)-[:TOUCHES]->(:SchemaElement)` for every query an agent ran with a question |
| Indexes | `graph/retrieval.py`, `graph/ledger.py` | `CREATE FULLTEXT INDEX ... IF NOT EXISTS`, `CREATE VECTOR INDEX ... OPTIONS {indexConfig: ...}` |

## How it works

The ask path:

```mermaid
flowchart TD
    Q[question from an agent] --> R{registry: does a stored<br/>template answer it?}
    R -- "yes: decision model picks the template<br/>and fills parameters from the graph" --> RUN[check read-only, run]
    R -- no --> G{can the schema<br/>answer it at all?}
    G -- no --> REF[refusal: reason and what is missing]
    G -- yes --> W[two independent writers<br/>each write a query]
    W --> C{same rows?}
    C -- yes --> T[store as template<br/>evidence: agreement] --> RUN
    C -- no --> AMB[ambiguous: both readings returned]
    AMB -- "agent calls resolve" --> T2[store as template<br/>evidence: caller choice] --> RUN
    RUN --> A[answer: rows, reading, trust, query]
```

`ask_compound` first splits a question into sub-questions (one routing decision, one value
decision), stores them as a plan graph, and sends each through the same path. Sub-answers are
stored, explained and reused like any other answer.

What the memory store holds. `why`, `impact`, "what to recompute" and the plan view are each
one path query over it:

```mermaid
flowchart LR
    Question -->|GOT| Answer
    Answer -->|USED| Decision
    Answer -->|FROM_QUERY| Query
    Query -->|INSTANCE_OF| Template
    Template -->|RESTS_ON| Decision
    Template -->|USES| SchemaElement
    Evidence -->|ABOUT| Template
    Decision -->|SUPERSEDES| Decision
    Answer -->|RECOMPILED_FROM| Answer
    Plan -->|PLANS| Question
    Plan -->|HAS_STEP| Step
    Step -->|ANSWERED_BY| Answer
    Step -->|DEPENDS_ON| Step
    SchemaSnapshot -->|HAS| SchemaElement
    SchemaElement -->|PROPERTY_OF| SchemaElement
    SchemaElement -->|RENAMED_TO| SchemaElement
```

### Trust

No person needs to approve anything; a person may. Trust is computed each time a template is
served, from the `Evidence` nodes about it:

- `medium`: two independent writers returned the same rows. Reuse without contradiction keeps
  it at `medium`: reuse alone never makes a template `high` (the reasons show the count).
- `high`: a caller chose this reading with `resolve` (`--by ID` on the CLI, `caller` on the MCP
  tool; the trust reasons say who, and a caller that gave no id is recorded as
  `caller:anonymous` and labelled so), or a named person or approver recorded an approval
  (`shuttle templates approve --by NAME`).
- `low`: nothing confirms it, or a contradiction, correction or schema change is newer than
  the confirmation, or a schema element it uses is gone.

A schema change since the template was written caps it at `medium`. Templates below `medium`
are not served. The full rule, every command and the Python entry points are in
[docs/reference.md](docs/reference.md).

### Searching templates

`uv run shuttle templates search "who is on call" [--graph NAME] [--limit N] [--json]` runs
the hybrid shortlist (full-text, vector and schema-graph arms fused by reciprocal rank in one
Cypher statement) at any registry size and prints each hit with its fused score and the arms
that found it. It is read-only; the search indexes are derived data, so the first run on a
registry says so and `--index` builds them (the one write). If the embedder differs from the
one that made the stored vectors the vector arm is skipped and the output lists the arms that
ran. `uv run shuttle embed [--rebuild] [--dry-run]` (re)embeds the memory store's templates and
recorded wordings with the configured embedder; a change of embedder re-embeds rather than
mixing vector spaces (every vector carries `model@dimensions`).

Embedders (`SHUTTLE_EMBEDDER`, shown in `shuttle config show`; all 256-dimensional, one vector
index):

| `SHUTTLE_EMBEDDER` | Model | Install | On disk |
| --- | --- | --- | --- |
| `auto` (default) | potion-base-8M when the `embed` extra is installed, else `hash` | - | - |
| `hash` | a hashed bag of words and trigrams: matches spelling, not meaning | nothing | 0 |
| `model2vec` | `minishlab/potion-base-8M` (static embeddings, no torch) | `uv sync --extra embed` | +58 MB packages, 30 MB weights |
| `embeddinggemma` | `google/embeddinggemma-2` text tower, Matryoshka-truncated to 256 (Apache-2.0, not gated) | `uv sync --extra gemma` | +870 MB packages (torch), 1.4 GB weights, +1.1 GB RAM |

The base install is 79 MB. Weights download once from Hugging Face on first use; a chosen
model that is not installed prints one line and falls back to `hash`.

On the ask path the match is two-stage once the registry holds more than 20 templates
(`SHUTTLE_TWO_STAGE_ABOVE`): the decision model first sees the shortlist's 15 templates, and a
choice under the 0.9 floor, or any "none", is asked again with every template
(`SHUTTLE_MATCH_FALLBACK=all`; `off` restores the one-stage shortlist above
`SHUTTLE_SHORTLIST_ABOVE`, 150). Measured on 120 questions: 94 right against 95 for every
template at 60 templates for 25% less, and 92 against 83 at 150 for 43% less, nothing
silently wrong, with potion-base-8M or the hash embedder
([docs/measurements.md](docs/measurements.md#two-stage-template-match-2026-12-09)).
The committed demo registry has 2 templates, so it never runs there.

## Field meanings and definitions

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
[docs/memory-queries.md](docs/memory-queries.md).

## More than one store

A company's facts live in more than one store. shuttle can answer over a SQLite store as well
as the Relate graph, and Relate stays the single memory and map. The SQL store's schema, the
templates written for it, every answer and every cross-store plan are nodes in the same
memory graph, so one path query says what a schema change in either store reaches.

Offline, no key:

```sh
uv run shuttle demo setup        # also builds data/finance.sqlite (4 tables, 4,919 rows, 0.37 MB)
# map both stores into a memory store and register the gold templates of the SQL demo
uv run shuttle demo seed-stores --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl
# rename a column in a copy of the SQL file, then ask the memory graph what it reaches
cp data/finance.sqlite data/finance-v2.sqlite
uv run shuttle demo rename-column data/finance-v2.sqlite payments.amount amount_usd
uv run shuttle drift --store data/company.rl --sql finance=data/finance-v2.sqlite --ledger data/memory.rl --dry-run
uv run shuttle impact payments.amount --sql data/finance.sqlite --ledger data/memory.rl
```

The `drift` dry run reports the renamed column, infers the rename from sampled values
(overlap 100%) and lists the 6 templates that would be demoted. `impact` is the same single
path query as for a graph property: from the column's `SchemaElement`, through `USES`, to the
stored SQL templates, the answers compiled from them and the plans whose steps used them.
Without `--dry-run`, `drift` demotes those templates so they are no longer served.

With `OPENROUTER_API_KEY` set (decision model only, no writer):

```sh
uv run shuttle ask --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl \
    "What is the lifetime payment total for account CUS-00072?"
uv run shuttle compound --store data/company.rl --sql data/finance.sqlite --ledger data/memory.rl \
    "How much has each Enterprise customer paid us in total?"
```

With more than one store, one decision chooses the store. When it says the question needs
several stores, `ask` first tries each store's registry, the most probable store first. If no
stored template answers, `ask` hands the question to the cross-store plan runner, which runs
each step on its store and joins the results on a shared key. When no stored template covers a
step and writers are configured, one writer call proposes the steps and each store's writers
write theirs; the later step's template takes the earlier column as a list parameter after the
key passes a value-overlap check. Each try is recorded in the memory store. The second command above is a cross-store plan; its output from a live run (two
decision calls, $0.0005, no writer):

```
compound question, 2 step(s) (routed); complete: yes; trust: high; model calls: 2 decide, 0 generate; cost $0.00046
[1] (company) Which customers are in the Enterprise segment?
    customer_id	customer
    "CUS-00008"	"Nettle Holdings Summit"
[2] (finance) Total amount paid by each customer in a given list of customers (customer_ids: 1 values of column customer_id of step 1)
    customer_id	total_paid	payments
    "CUS-00008"	604891.0	49
join (inner): step 1.customer_id = step 2.customer_id; 1 rows
    customer_id	customer	total_paid	payments
    "CUS-00008"	"Nettle Holdings Summit"	604891.0	49
```

After these two live asks, `impact payments.amount` above also counts their answers and plan.
How targets, read-only SQL, the schema map and cross-store plans work is in
[docs/reference.md](docs/reference.md#more-than-one-store).

## Measured results

Each row is one run on 2026-12-09. Scoring compares result rows with the rows of a gold
query on the same store. No person checked answers by hand; 69 answers were checked by one
rater that was itself a model (see the table). The headline scorer ("required columns") asks
that the answer hold the values of the gold columns the question asks for. Definitions, full tables and every
caveat are in [docs/measurements.md](docs/measurements.md). The single-store, SQL and
cross-store question sets are in `data/`; the compound question sets and the public benchmark
graphs are not in this repository.

| What | Result | n | Reproduce | Caveat |
| --- | --- | --- | --- | --- |
| Demo: first asks against repeats | 13 calls, $0.0135, 13.6 s of model time against 3 calls, $0.00023, 0.9 s | 3 question pairs, 1 run | `uv run shuttle demo run` | questions chosen for the demo |
| Live demo from a fresh clone | every step ok, 23 model calls, $0.0211, 24 s | 1 run | `uv run shuttle demo run --mode live` | prompt cache warm; cold, the same calls cost $0.0599 |
| Template shortlist with a real embedder | recall@15 of the one-statement hybrid 94 to 98% (potion-base-8M or EmbeddingGemma 2) against 88 to 90% (hashed) at 150 to 448 templates; end to end the two-stage match (shortlist 15, then every template on an uncertain choice or "none") got 94 right against 95 for every template at 60 templates ($0.00078 against $0.00104) and 92 against 83 at 150 ($0.00116 against $0.00203), none silently wrong | 174 queries offline; 120 questions end to end, a second run identical | `scripts/retrieval_eval.py`, `scripts/eval.py --fallback all --fallback-on-none yes [--pad-to 150]` | padded with schema-derived distractors; synthetic data; the "none" rule was chosen on the 60-template rows |
| Cold start with writers, empty registry, company test split | 221 of 282 right (78.4%) on the required-columns scorer, 233 (82.6%) if a caller picks the first reading of an ambiguous question; exact 26.6%, overlap 86.5%; 20 of 20 unanswerable refused; $0.0040 per question, median 1.3 s | 282 | `scripts/stream.py` | the rule that two results agree when they differ only in columns shown was set after seeing 51 of these questions |
| Learning curve of that run | registry hits 0% in questions 1-25, 56% in 76-100, 80% in 176-200; cost per question $0.0077 falling to $0.0022 | 282 | same | new shapes keep arriving, so the share drops again at the end |
| Same questions asked again | 226 of 282 right (80.1%); 244 from the registry, 6 to the writers; $0.00031 per question, median 0.02 s | 282 | same | 39 answers scored wrong at medium trust are served again |
| Held-out paraphrases, other values | 37 of 50 (74%) reused a stored template, 32 of those 37 right (86.5%); 12 went to the writers again | 50 | same | generated paraphrases, 3 to 4 per shape |
| Answers scored wrong at medium trust, hand-checked | of 39: 1 wrong, 4 another defensible reading, 28 right but presented differently, 6 scorer or gold artefacts; of 30 scored right: 29 right | 69 | answers from the run above | one rater, itself a model (no person checked) |
| Cheaper writers (`SHUTTLE_WRITERS=cheap`: haiku + haiku, alternate prompt) | 111 of 150 right against 119 for the default pair; $0.0011 against $0.0047 per question; 26 against 14 scored wrong at medium trust | 150 | `scripts/stream.py --sample 150 --primary claude-haiku-5-5 --second claude-haiku-5-5 --second-prompt alternate` | agreement of one model with itself is weaker evidence; one run |
| Schema notes on against off | no measurable effect on a graph with clear names: 80 against 83 right (86 against 85 with the first reading picked); 11 against 7 ambiguous | 100 | `scripts/stream.py --sample 100`, with `SHUTTLE_SCHEMA_NOTES=off` | clear names; one run each |
| Badly named schema (cryptic twin): drafted field meanings | 77 of 100 right with drafted meanings against 63 without and 60 for a tool-loop agent writing its own Cypher; asked again 80 against 68; held-out paraphrases 36 of 43 against 26 of 43; drafting cost $0.37 once | 100 (43 paraphrases) | `shuttle demo cryptic`, `shuttle describe`, `scripts/stream.py --sample 100` | synthetic twin; one run each; baseline agent built for this test |
| Drafted meanings against the hidden mapping | 200 of 225 right, 19 partly, 6 wrong; 137 of 141 high-confidence ones right, 0 wrong | 225 | `shuttle describe` on the twin | graded by a model with a written rubric, no person |
| Agent in the loop, first asks, empty memory: plain agent / shuttle `writers` / shuttle `teach` | 62 / 61 / 63 of 70 right; $0.0017 / $0.0102 / $0.0018 per question; median 7.8 / 10.2 / 7.9 s | 70 | head-to-head harness (not in this repository); `SHUTTLE_MISS=teach uv run shuttle mcp` | haiku agent; one run each; plain and writers rows are the harness's recorded runs |
| Agent in the loop, later asks of the same kinds: plain / `writers` / `teach` | 58 / 59 / 61 of 68 right; $0.0017 / $0.0075 / $0.0015; 7.8 / 8.2 / 6.6 s; from memory 41% (`writers`), 35% (`teach`) | 68 | same | answers from memory cost $0.0011 and 5 s; the rest cost a first ask; 2 memory-served answers scored wrong in teach, 3 in writers |
| Agent in the loop, the same 70 questions again, `teach` | 62 of 70 right; $0.0011 per question, median 4.7 s; 40 (57%) from memory at $0.0006 and 3.9 s each | 70 | same | 4 of the 40 memory-served answers scored wrong: taught queries that were wrong the first time, served again |
| A second, differently prompted agent on the memory the first one taught | 25 of 70 answered from memory, 24 right, $0.0009 each; 60 of 70 right overall | 70 | same | its rewording of questions cost accuracy on the ones it wrote itself (36 of 45) |
| Registry only, company graph, test split | 203 of 292 correct (69.5%), 0 silently wrong, 20 of 20 unanswerable refused, $0.00061 per question | 292 | `scripts/eval.py` | templates are the gold queries of other paraphrases |
| The same, on questions of registered shapes | 92.7% correct | 219 | same | same |
| Answerability decision | 31 of 32 unanswerable questions refused before a writer is called; about 8 of 451 answerable ones refused wrongly | 483 | same | threshold chosen on the dev split |
| Compound questions, proposer and writers on | 89 of 92 gold lookups returned, 39 of 40 complete, $0.0056 per question; a repeated compound question made about two decision calls (2.15 on average, $0.0020) | 40 | `scripts/compound_eval.py --proposer --writer` | registry seeded with gold queries; templates the writers add change the routing state, so a repeat pays again; question files not included |
| Compound questions, writers off | 40 of 40 routed to the gold templates; 85 of 92 gold lookups returned; repeats made no call only because the registry never changed | 40 | `scripts/compound_eval.py` | registry seeded with gold queries; question files not included |
| Schema drift | 1 rename inferred (overlap 100%), 8 of 73 templates demoted, a high-trust question refused afterwards | 1 store, 1 hand-made change | `uv run shuttle drift` | one change |
| Two stores, SQL-only questions, gold templates seeded | 44 of 45 right, 0 wrong | 45 | `scripts/sql_eval.py` | the fallback for "several" is exercised by 7 questions |
| Two stores, SQL written by the writers, nothing seeded | 37 of 45 right, 3 wrong, 5 unanswered; asked again 38 right, all from the registry | 45 | `scripts/sql_eval.py --writer` | |
| Two stores, cross-store questions, gold templates seeded | 20 of 20 right plans and joined rows | 20 | `scripts/sql_eval.py` | 5 question shapes |
| Two stores, cross-store questions, **nothing seeded** (writers on) | **13 of 20 exactly right** asked cold and 13 of 20 asked again (before: 0 of 20); all 20 planned, written, joined and registered; cold mean $0.0077 per question (58 decision calls, 20 questions), asked again mean $0.0010 | 20 | `scripts/sql_eval.py --writer` | the 7 not right are the NPS shapes: the writers average without `round(..., 2)`, the gold rounds (checked in two writer queries from the cache, not row by row); one run |
| Public graph (northwind), whole loop | 12 of 30 exactly right, 25 by the writers; asked again, same accuracy at $0.00004 per question | 30 | `scripts/stream.py` | exact scorer only; graph not included |
| Public graphs (movies, northwind, nba), registry only | 0 to 10% correct | 30 each | `scripts/eval.py` | reuse is rare without recurring questions; graphs not included |

Not measured: the prose synthesis of a compound answer, and questions from real users.

**With an agent in the loop.** In a head-to-head harness (an agent driven by
`claude-haiku-5-5`, the small company graph, one run per condition) the plain agent writing
its own Cypher got 88.6% of 70 first asks right at $0.0017 per question. shuttle with its two
writers was no more accurate (87.1%) and six times as expensive ($0.0102; $0.0025 with the
cheap pair). That is why the MCP server now defaults to teach mode, where the agent writes
the query and shuttle keeps it: 90.0% at $0.0018 on first asks, and 89.7% at $0.0015 against
85.3% at $0.0017 for the plain agent on later asks. The margins on later asks are small and
from single runs; see [docs/measurements.md](docs/measurements.md#teach-mode).

## AI tools used

| Tool | Role |
| --- | --- |
| `google/gemini-decision-1` (OpenRouter Decisions API) | Every runtime decision: template choice, parameter values, answerability, result check, store choice, compound routing. It returns options with probabilities, which are stored. |
| `claude-opus-5-5` and `claude-haiku-5-5` (Anthropic API) | The two independent query writers. `claude-haiku-5-5` also writes sub-questions when routing fails, and the optional prose summary of a compound answer. |
| `minishlab/potion-base-8M` via `model2vec` (local, optional: `uv sync --extra embed`) | Embeddings for the hybrid shortlist of large registries (the default when installed). A hashed bag of words stands in without it. |
| `google/embeddinggemma-2` via `sentence-transformers` (local, optional: `uv sync --extra gemma`, `SHUTTLE_EMBEDDER=embeddinggemma`) | The heavier embedder for the same search; measured no better end to end. |
| Claude Code | Used to write this repository's code, tests and documentation. |

## Limitations

- Two writers agreeing approves a shared reading, not a correct one. Both can make the same
  mistake. The reading is returned with every answer so the caller can check it.
- Paying once is the aim, not a guarantee: asked a second time, 6 of 282 questions still went
  to the writers and 11 were still ambiguous; with the proposer and writers on, a repeated
  compound question still makes new decision calls.
- An approved wrong answer is served again. In the cold start 39 answers were scored wrong at
  medium trust (a model's hand-check found 1 of them truly wrong and most of the rest right
  but shown differently); all were served again at medium. Trust `medium` means two writers
  agreed, nothing more.
- An agent can teach a wrong query. It is never served on the agent's word: one independent
  check of the result decides, and 13 of 53 taught queries were kept unserved. But the check
  judges plausibility, not truth: one taught query that counted tickets by a wider rule than
  the question meant passed it and was served to two later questions at trust `medium`.
  Nothing but the reading, a later failed check, a correction or a person catches that.
- Teach mode saves little when questions do not recur: a first ask costs what the plain
  agent costs, and only a quarter to a third of later asks of the same kinds came from
  memory in the measurement.
- Cross-store questions with nothing seeded were 0 of 20 right while the plan runner used
  stored templates only; it now asks each store's writers for a step no template covers (13 of
  20 right, one run). The plan comes from one writer call, so a wrong split or key shows up as
  a refused step or a wrong join, not as an error; the key is checked by value overlap only.
- Schema notes had no measurable effect on the demo graph, whose names are already clear. On
  the cryptic twin, drafted meanings moved 63 right of 100 to 77 (one run, synthetic data,
  meanings graded by a model). 6 of 225 drafted meanings were wrong and nothing but a
  caller's correction or a later contradiction finds them; a wrong meaning at high
  confidence would mislead the writers (none of the 141 high-confidence ones was wrong here).
- Learning from use is recorded and shown, but its own effect on accuracy is not separated
  from the drafted meanings in the measurement. A corrected decision does not adjust a
  definition. Definitions of kind `reading` are recorded only for a named caller.
- `describe` samples up to 2,000 rows per label; a rare coded value outside the sample gets no
  meaning. Staleness is detected for coded fields only (fewer than 20 distinct values).
- Reuse depends on questions that recur. On public benchmark questions with no paraphrases the
  registry rarely applies.
- A stored template keeps the reading written for its first question, so a reused answer's
  reading names the original values. The parameters shown are the ones used.
- One `.rl` file admits one open connection, used from the thread that opened it: one process
  per memory store, one call at a time.
- The second store is SQLite only.
- The demo data is synthetic. The evaluation sets are generated paraphrases, not real users'
  questions.
- The decision model is non-deterministic across runs. Every reported number is a single run.

## Licence

Licensed under Apache-2.0, the licence Relate uses; see
[LICENSE](LICENSE). The demo data is synthetic and under the same licence; see
[data/README.md](data/README.md).

More documentation: [docs/reference.md](docs/reference.md) (how a question is answered, every
command, demo data, development), [docs/measurements.md](docs/measurements.md),
[docs/mcp.md](docs/mcp.md), [docs/demo-script.md](docs/demo-script.md) (a two-minute
recording).
