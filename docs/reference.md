# Reference

How shuttle answers a question, every command, the Python entry points, the demo data and
the repository layout. The [README](../README.md) is the overview; measured results are in
[measurements.md](measurements.md); the MCP tools are in [mcp.md](mcp.md).

## How a question is answered

`ask` tries a list of rungs in order and stops at the first one that produces a query that
runs. The order is a setting (`SHUTTLE_ORDER`, or `--order`); the default is
`registry,generator`:

1. **registry**: stored, parameterised query templates in the memory store. One decision
   picks a template or "none" from the whole registry (compact schema and one line per
   template in the state; a hybrid shortlist only above 150 templates); a match below
   p = 0.90 is not used. One more call fills every parameter from options drawn from the
   graph, the schema or the question. A match below p = 0.97 gets a result check (question,
   query, a few rows) and falls through if it fails.
2. **generator**: the miss path (`src/shuttle/misspath/`). First one decision asks whether the
   schema can answer the question at all; if not, a refusal, and no writer is paid. Otherwise
   two writers each return a query, its parameters and a one-sentence reading of the question.
   Each query must be read-only, name only schema elements that exist, and run within the
   timeout; a writer gets one repair turn after an error or an empty result. If both results
   hold the same rows (columns in any order; one may show extra columns; or both queries end in
   `ORDER BY ... LIMIT n` and differ only in which rows tied on the sort key at the cut, which the
   trust reasons then say was arbitrary) the answer is served
   and the query is registered as a template, literals turned into parameters. If they differ
   the outcome is `ambiguous`: both readings with a preview of their rows, and the caller picks
   one with `resolve`. A writer is paid once per prompt: asking again reads the memory store.
3. **grammar** (optional, off by default): a decision model picks from schema-derived menus
   and a pure compiler writes the query.

If no rung answers, the result is a refusal with a reason and what is missing. Every decision,
generation, query, outcome and the settings in force are nodes in the memory store; `replay`
re-runs all of it, writers and agreement included, with no model call.

### Trust

No person needs to approve anything. Approval is evidence, stored as `Evidence` nodes
attached to a template, and the trust level is computed from it each time the template is
served (`src/shuttle/trust.py`):

| level | rule |
| --- | --- |
| low | no positive evidence stands (none yet, or a contradiction or correction is newer than all of it), or a schema element the template uses is gone |
| medium | two independent writers agreed on the result |
| high | a caller chose this reading with `resolve` (recorded as approver `caller:<id>`, `caller:anonymous` when no id was given, shown in the trust reasons), or a named person or approver recorded an approval (`templates approve`). Reuse alone, even 3 checked reuses with no contradiction, stays medium; the count is shown in the reasons |

A schema change since the template was written caps it at medium. Negative evidence is a
**contradiction** (two answers from the same template and parameter values differ) or a
**correction** (`correct` on a decision the template was registered from; `correct` also lists
the templates reached, the answers served from them and the plans that used those answers);
either demotes the template
to low until new positive evidence arrives. A reuse whose result fails the result check
demotes the template one level only when the question is one it was written or taught for;
for another wording it is recorded as `reuse_failed` (the match or the values chosen for that
wording were wrong) and demotes nothing. A value the template's own question did not state
is not a constant: when it is served for another question the decision model chooses it
again, with the stored value as one option, or the template is not served. The registry serves templates at or above
`SHUTTLE_MIN_TRUST` (default medium). `proposed`/`approved` is derived: approved means medium
or higher. Every answer carries `trust`, `trust_reasons`, `path` (`registry` or `writer`),
`reading` and `reused`. Single-writer mode and `SHUTTLE_ON_DISAGREE=serve_primary` serve
answers at low trust and do not approve them.

### Compound questions

`shuttle compound` (Python: `shuttle.plan.ask_compound`) takes one question and returns every
sub-answer with its path, trust, reading and rows as one machine-readable bundle. It writes a
prose answer only with `--synthesize`: the caller is an agent.

1. **route** (one decision call): is the question compound, and which registered template does
   lookup 1..6 (one `choice` per lookup over the template list, plus "none" and "unlisted").
2. **expand** (one decision call): which grounded values the question gives for each routed
   template's parameters, one yes/no per value, so "compare A and B" becomes the same lookup
   twice. A parameter with no value in the question is filled from an earlier step's rows by
   one more decision.
3. Each sub-question, phrased as the template's own question with the values in place, goes
   through `ask` (registry, then writers, then refusal), so it is recorded, explained and
   reused like any other answer.
4. Only when a part has no template or cannot be instantiated does one `generate` call
   (`claude-haiku-5-5`) write the sub-questions, with `{{s1.column}}` placeholders for values
   an earlier step finds.

The plan is stored as a graph: `(:Plan)-[:PLANS]->(:Question)`,
`(:Plan)-[:HAS_STEP]->(:Step)-[:ANSWERED_BY]->(:Answer)`, `(:Step)-[:DEPENDS_ON]->(:Step)`,
`(:Step)-[:ROUTED_TO]->(:Template)`, `(:Plan)-[:RESTS_ON]->(:Decision)`. A judgment the memory
store already holds for the same state is served from it, so asking a compound question again
makes no model call while the registry is unchanged. Once writers have added templates the
routing state differs, so a repeat pays again: measured with the proposer and writers on, a
repeated compound question made about two decision calls (see docs/measurements.md).

### Provenance and drift

`why`, `impact`, the "what to recompute after a correction" query and the plan DAG are each
one Cypher statement over the memory store (`src/shuttle/graph/provenance.py`).

`drift` keeps a snapshot of the data graph's schema in the memory store as `SchemaElement`
nodes (the same nodes templates point at with `USES`), with a description and sampled values
for every property. A later run diffs the live schema against it, proposes renames (a removed
and an added property of one owner whose sampled values overlap by 80% or more), records
"contradiction" evidence by `schema-drift` on every template that uses a removed element (its
trust drops to low and `ask` stops serving it), marks the elements as gone and takes a new
snapshot. `--dry-run` only reads.

For large registries a hybrid shortlist runs before the template decision
(`src/shuttle/graph/retrieval.py`): one Cypher statement that fuses a full-text `SEARCH`, a
vector `SEARCH` and a schema-graph source by reciprocal rank, with the servable filter applied
before each `LIMIT`. On the ask path the match is two-stage above `SHUTTLE_TWO_STAGE_ABOVE`
templates (default 20): the decision model first sees the shortlist's 15 templates, in
registry order, and a choice under the 0.9 floor, or any "none", is asked again with every
servable template (`SHUTTLE_MATCH_FALLBACK=all`; `widen` and `check` were measured and lost;
`off` is the old one-stage shortlist above `SHUTTLE_SHORTLIST_ABOVE`, default 150). At or
below the threshold the decision model sees every template. Teach mode keeps its own one-stage
search. Embeddings are local and
optional (`SHUTTLE_EMBEDDER`): `uv sync --extra embed` installs `model2vec`
(`minishlab/potion-base-8M`, 256 dimensions, the `auto` default when installed);
`uv sync --extra gemma` installs sentence-transformers for `google/embeddinggemma-2` (text
tower, truncated to 256); without either a deterministic hashed bag of words stands in.
`shuttle embed [--rebuild] [--dry-run]` (re)embeds the memory store. `shuttle templates search TEXT` runs the
shortlist at any size, read-only, and prints each hit's score and which arms found it
(`--index` builds the derived indexes first).

### Blind spots, second opinions and correcting once

When a stored query turns out to be wrong, the answers that used it can be listed and
recomputed. None of this calls a model.

**Blind-spot notes.** When a stored query compares a field with fixed values (a string in the
query text, or a `$parameter` compared with `=`, `IN` or `<>`), shuttle compares those values
with the distinct values in the data. It keeps this only for text fields with at most 12
distinct values. It records `(:Template)-[:FILTERS]->(:SchemaElement)` with the values
(`constants`, `params`, `negated`), `SchemaElement.value_set` and `value_set_at` (the distinct
values and when they were read) and `Template.filters_at` (when the stored query was last read).
The note is one line, for example "reads 3 of 5 values of Invoice.status; leaves out refunded,
void". It is shown with an answer only when the question did not itself name those values.
A comparison it cannot place with certainty (an unknown variable, a function around the
property, mixed selecting and excluding comparisons, a non-string value) is skipped. The note
never changes trust, prompts or thresholds. It appears as `note:` lines in `shuttle ask`
output (`blind_spots` with `--json`), as `blind_spots` in the MCP `ask` result (only when not
empty) and in the explorer. A stored query is read the first time it answers;
`shuttle blindspots --store GRAPH.rl --ledger MEMORY.rl` reads every stored query at once
(`--force` reads them again, `--dry-run` writes nothing and lists the notes already stored).

**Second opinion.** For a stored query with such a comparison, `recall` looks for other stored
queries about the same data (they read at least half of what it reads) of two kinds. One reads
the same field differently: with no fixed values, or with values the first leaves out. The
other looks for the same word on another field: the word the first compares one field with is
also a value of a field the first does not read, and the other stored query compares that
field. Each comes with a path through the memory graph (`weave.SECOND_OPINION`,
`weave.OTHER_FIELD`). A second opinion is a lead for a person or an agent to check; nothing is
changed by it.

**Recall and correct once.** `shuttle recall TEMPLATE_ID` (an id or a unique start of it) lists
every answer that rested on one stored query, to which agents, when, with notes and second
opinions: one Cypher statement (`weave.RECALL`). `--correct-with OTHER_ID --by NAME` corrects
it once. The other stored query is recorded as confirmed by NAME, the old one gets "correction"
evidence (so the trust rule stops serving it), the old one's recorded wordings now lead to the
new one, and `(new)-[:CORRECTS]->(old)` is written. Every answer that rested on the old query
is then shown as "answered from a since-corrected query" by following the graph
(`weave.SINCE_CORRECTED`); no property is set on those answers. `--cypher TEXT` (with
`--params JSON`) corrects with a query a person wrote instead: it is checked read-only and
registered as a stored query confirmed by NAME. `--recompute` runs the correcting query again for
those answers with the values each was asked with, with no model call, and records a new answer
linked `RECOMPILED_FROM` the old one. An answer whose values cannot be carried over is listed as
skipped, with why. `--dry-run` writes nothing. Nothing is deleted: the old stored query and the
old answers stay. The MCP tool `recall` does the same ([mcp.md](mcp.md)).

The graph additions are additive: `FILTERS`, `CORRECTS`, `SchemaElement.value_set`,
`SchemaElement.value_set_at` and `Template.filters_at`. Nothing that existed was changed.

### Readings for one asker or one team

A correction has a scope. `everyone` (the default) is the correction above. `me` keeps the old
stored query for everyone else and records the corrector's own reading of the same words;
`team` does the same for every member of a team. In the memory graph:

```text
(:Template)-[:ALTERNATIVE_TO {by, note, scope, at}]->(:Template)   another reading of the same words
(:Agent)-[:READS_AS {by, note, at}]->(:Template)                   this asker's reading
(:Team)-[:READS_AS {by, note, at}]->(:Template)                    this team's reading
(:Agent)-[:MEMBER_OF {at}]->(:Team)
```

The stored queries joined by `ALTERNATIVE_TO` or `CORRECTS` (either direction) are one family
of readings. Its default, everyone's reading, is a member that has not been corrected and is
no alternative (or one that later corrected another for everyone). An alternative is never
offered to the matcher on its own. When `ask` has matched a stored query, one statement
(`LOOKUP` in `src/shuttle/graph/readings.py`) walks from the asker to the readings of that
family:

```cypher
MATCH (m:Template {id: $template_id})-[:ALTERNATIVE_TO|CORRECTS*0..8]-(r:Template)
WITH collect(DISTINCT r) AS family
RETURN
  COLLECT { MATCH (:Agent {name: $asker})-[c:READS_AS]->(:Template)
                  <-[:CORRECTS*0..8]-(t:Template)
            WHERE t IN family AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN t.id ORDER BY c.at DESC } AS yours,
  COLLECT { MATCH (:Agent {name: $asker})-[:MEMBER_OF]->(g:Team)-[c:READS_AS]->(:Template)
                  <-[:CORRECTS*0..8]-(t:Template)
            WHERE t IN family AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN {team: g.name, id: t.id} ORDER BY c.at DESC } AS teams,
  [t IN family WHERE (NOT EXISTS { (t)-[:ALTERNATIVE_TO]->(:Template) }
                      OR EXISTS { (t)-[:CORRECTS]->(:Template) })
                 AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) } | t.id] AS everyone,
  COLLECT { MATCH (h)-[c:READS_AS]->(:Template)<-[:CORRECTS*0..8]-(t:Template)
            WHERE (h:Agent OR h:Team) AND t IN family
              AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN {holder: h.name, team: h:Team, id: t.id, at: c.at} ORDER BY c.at } AS held,
  [t IN family | {id: t.id, question: t.canonical, at: t.at,
                  alternative: EXISTS { (t)-[:ALTERNATIVE_TO]->(:Template) }
                               AND NOT EXISTS { (t)-[:CORRECTS]->(:Template) },
                  retired: EXISTS { (t)<-[:CORRECTS]-(:Template) }}] AS family,
  COLLECT { MATCH (a:Template)-[x:ALTERNATIVE_TO]->(:Template) WHERE a IN family
            RETURN {id: a.id, note: x.note, by: x.by} ORDER BY x.at } AS notes
```

`shuttle.readings.choose` serves the first of: the asker's newest reading (`yours`), their
team's (`teams`), everyone's. A reading that is not servable by the trust rule, or that holds
a literal for another question, or whose parameters the question's values do not fit, is
passed over, and the answer says so in `reading_note`. The values the question was matched
with carry over to the reading served (`carry_values`, as for recompute: the same field, or
the same word on another field when the data holds it there); when they do not, its parameters
are filled from the question as for any match, under the same value rules. A preference whose
stored query is corrected later follows `CORRECTS` to the query that replaced it. A
correction for `everyone` of an answer that was served from one asker's reading corrects the
family's default; the asker keeps their reading.

Every answer from a family with more than one reading carries `reading_for` (`"you"`,
`"team:NAME"` or `"everyone"`), `reading_label` (a short label taken from the fields the
reading compares and the others do not, else the fixed values that differ, else the note left
with the correction), `readings` (each live reading: `template_id`, `reading`, `held_by`,
`everyone`, `served`), `other_readings` (`template_id`, `reading`, `held_by`: other askers' and
teams' readings that differ from the one served) and, when a preferred reading was passed
over, `reading_note`. A family with one reading adds none of these keys, and a memory with no
`ALTERNATIVE_TO` edge answers exactly as before. Recompute for `me` or `team` re-runs only
that asker's (or the team's members') earlier answers of the old query; the others' answers
are not marked.

```sh
uv run shuttle recall OLD_ID --correct-with NEW_ID --by ops-agent --for me --recompute \
    --store data/company.rl --ledger data/memory.rl
uv run shuttle recall OLD_ID --correct-with NEW_ID --by lead --for team --team ops ...
uv run shuttle ask "What is the overdue balance for enterprise accounts?" --as ops-agent ...
```

In `shuttle try`: `/correct --for me TEXT` (also `--for team`, `--for everyone`), `/as
NAME@TEAM`, `--team NAME`; `shuttle try --tour readings` runs the two-asker steps. Askers are
named by `caller` (MCP), `--as` (CLI) or the session's agent name; an ask with no name gets
everyone's reading. Asking across several stores (`target`) does not look up readings yet.

### Findings

A conclusion an agent reached over several queries is kept with `note`: the text, who wrote
it, a `RESTS_ON` relationship to each answer with the digest of its rows, the fields it is
about (derived from the answers' queries), and the ordered steps the agent took, including the
ones that led nowhere. `find` searches findings with one statement (full-text, vector, and
paths through fields, entities, question wordings, the caller's recent answers and dead-end
steps, fused by reciprocal rank) and runs the queries under each hit again to say whether the
supporting rows are the same. `rerun` runs a finding's steps again, as they were or with one
component changed, with no model call. `why`, `impact` and `recall` list the findings that
rest on an answer, a field or a stored query. Details, limits and the measurement:
[`findings.md`](findings.md).

### More than one store

- **Targets.** `src/shuttle/targets/` holds a `Target` protocol (`describe`,
  `check_read_only`, `run`, `values`, a `dialect`). The Relate behaviour sits behind it
  unchanged; `SqliteTarget` is the second implementation (standard-library `sqlite3`). SQL
  text is only in `targets/sqlite.py` (and the demo's gold queries in `targets/demo_sql.py`);
  Cypher stays in `graph/`.
- **Read-only SQL.** The file is opened with `mode=ro`; the session sets `query_only`, turns
  `trusted_schema` off and allows no attached database; an authorizer permits only `SELECT`,
  reads of the main database and functions outside a denylist; the statement must be one
  `SELECT`/`WITH` statement with named parameters only. Values are always bound. A progress
  handler enforces the statement timeout; results are capped.
- **The schema map.** `shuttle drift --sql` snapshots the SQL schema into the memory graph:
  tables as label elements, columns as property elements, foreign keys as relationship
  elements with `REFERENCES` between their tables, every element tied to its `(:Target)`.
  Columns whose sampled identifiers are all values of one graph property get a proposed
  `JOINS_TO` edge (`payments.customer_id` to `Customer.id` in the demo).
- **Routing.** With more than one store, one decision chooses the store from compact schema
  descriptions, or says the question needs several. A low-confidence choice is a refusal that
  names the stores. On "several", `ask` tries each store's registry in turn (most probable
  first, registry only), and if no stored template answers, hands the question to the
  cross-store plan runner. Each try and the hand-off are recorded as rule decisions
  (`slot: fallback`, method `local`) that the answer rests on, so `why` shows them.
- **Writers.** For a SQL store the writers get the SQL dialect rules and the tables in the
  cached part of the prompt and return SQLite SQL with named parameters. The prompts of the
  Relate-only path are byte-for-byte unchanged.
- **Cross-store plans.** `shuttle compound --sql ...` routes the parts of a question over the
  stored templates of every store. A step whose template takes a list parameter is fed from
  the column of an earlier step's result, and the two results are joined in Python on that key
  (`--join inner|left`). The join is a `(:Join)` node in the plan graph with `LEFT`/`RIGHT`
  steps and `ON_KEY` schema elements. A part with no template is reported, not written.
- **Limits.** SQLite only; one join kind per plan and sequential feeds only; join-key
  proposals come from sampled value overlap and stay "proposed"; the SQL reader is
  conservative, so a column in an unusual construct is linked through its table only.

## Commands

Every command prints one line and exits non-zero on a user error. Every command that writes
takes `--dry-run` (no model calls, no writes). `--ledger` names the memory store (a `.rl`
file); it defaults to `$SHUTTLE_LEDGER`. `shuttle COMMAND --help` lists every option.

```sh
export SHUTTLE_LEDGER=data/ledger.rl                 # or pass --ledger to each command
uv run shuttle templates add --store data/company.rl --by me --approved-by me --literals \
    --question "Who is on call for kiln-api?" \
    --cypher "MATCH (e:Employee)-[:ON_CALL_FOR]->(s:Service {name: 'kiln-api'}) RETURN e.name AS name"
uv run shuttle templates list
uv run shuttle templates approve TEMPLATE_ID --by me
uv run shuttle templates search "who is on call" --limit 5   # hybrid search with per-arm scores
uv run shuttle templates impact Service.name --store data/company.rl   # what a rename breaks
uv run shuttle ask "Who is on call for cobble-queue?" --store data/company.rl [--order registry,grammar] [--json]
uv run shuttle resolve ANSWER_ID 1 --by me --store data/company.rl   # choose reading 1 of an ambiguous answer
uv run shuttle explain ANSWER_ID                    # the query and every decision behind it
uv run shuttle correct DECISION_ID CHOICE --by me --store data/company.rl   # supersede + recompile
uv run shuttle replay --store data/company.rl       # re-run every recorded answer: zero model calls
uv run shuttle compound "Compare the headcount per role of Identity and Billing Systems." \
    --store data/company.rl [--json] [--synthesize] [--no-proposer]
uv run shuttle plan list
uv run shuttle plan show PLAN_ID                    # the step DAG: dependencies, reuse, trust
uv run shuttle plan replay --store data/company.rl  # re-derive every plan: zero model calls
uv run shuttle why ANSWER_ID [--json]               # decisions, template, evidence, schema elements, plans
uv run shuttle impact Customer.region --store data/company.rl   # templates, past answers and plans it reaches
uv run shuttle drift --store data/company.rl [--dry-run]        # diff the live schema against the snapshot
uv run shuttle blindspots --store data/company.rl --ledger data/memory.rl [--force] [--dry-run] [--json]   # note what stored queries leave out
uv run shuttle recall TEMPLATE_ID --ledger data/memory.rl [--json]   # every answer that rested on one stored query
uv run shuttle recall TEMPLATE_ID --correct-with OTHER_ID --by me --recompute \
    --store data/company.rl --ledger data/memory.rl [--note TEXT] [--dry-run]   # correct it once, recompute
    # [--for me|team|everyone] [--team NAME]: whose reading changes (see "Readings for one asker")
uv run shuttle note "TEXT" --title "TITLE" --answer ANSWER_ID --caller me \
    --store data/company.rl --ledger data/memory.rl [--dry-run]   # keep a conclusion with the answers it rests on
uv run shuttle find "QUESTION" --store data/company.rl --ledger data/memory.rl [--ruled-out] [--no-check]   # stored conclusions, with freshness
uv run shuttle rerun FINDING_ID [--params JSON] [--replace OLD=NEW] [--overrides JSON] [--dry-run] \
    --store data/company.rl --ledger data/memory.rl   # run a finding's steps again, as they were or changed
uv run shuttle findings list | show FINDING_ID      # stored findings: docs/findings.md
uv run shuttle mcp --store data/company.rl          # the same tools for an AI agent: docs/mcp.md
uv run shuttle ui --ledger data/ledger.rl --store data/company.rl   # the explorer on your memory store
```

Field meanings and definitions: `shuttle describe --store S.rl --ledger M.rl [--model M]
[--per-call N] [--sample N] [--sql [NAME=]PATH] [--dry-run]` drafts them (with `--sql` for the
SQL stores); `shuttle definitions list | show NAME | set NAME MEANING --by ID [--reads A.b,C]
[--value V] [--keep-templates]` reads and sets them (`shuttle meanings list | show | correct |
refresh` is the same store by field); `shuttle impact NAME --definition` is what rests on one.
A definition a person or caller set is never replaced by a draft; a schema note outranks
both. `shuttle demo cryptic --out DIR` builds the badly named twin of the demo data.

Schema notes: a `<store>.schema-notes.toml` beside a store (the demo ships
`data/company.schema-notes.toml`) is attached to the schema the models see. The recorded demo
was made without notes, so to replay the demo's memory store from the command line set
`SHUTTLE_SCHEMA_NOTES=off`:
`SHUTTLE_SCHEMA_NOTES=off uv run shuttle replay --store data/company.rl --ledger data/demo-run/memory.rl`.

From Python: `shuttle.pipeline.ask(question, graph, ledger, provider, settings)` returns an
`Answer`, a `Refusal` or an `Ambiguous`; `resolve(answer_id, choice, graph, ledger)`,
`explain`, `correct`, `recompile`, `replay`; templates: `shuttle.registry.register_template`,
`register_from_answer`, `TemplateStore.add_evidence / approve / impact`;
`shuttle.targets.router.ask_routed` for several stores.

## Demo data

A synthetic, fictional software company ("Larkspur": customers, tickets, invoices, services,
deployments, incidents) in one connected graph, plus a SQLite finance store for the same
customers. Nothing in it comes from a real source; see [data/README.md](../data/README.md) for
provenance and licence and [data/SCHEMA.md](../data/SCHEMA.md) for the schema.

```sh
uv run shuttle demo setup                      # data/company.rl and data/finance.sqlite; offline
uv run shuttle demo generate --scale small --seed 7 --out data/company.rl --force   # or regenerate
uv run shuttle demo generate --scale medium --dry-run                               # counts only
uv run shuttle demo questions --store data/company.rl --out data/questions.jsonl
uv run shuttle store dump data/company.rl --out results/company.jsonl.gz            # portable dump
uv run shuttle store load results/company.jsonl.gz --out results/copy.rl [--check|--dry-run|--force]
uv run shuttle store query data/company.rl 'MATCH (c:Customer) RETURN count(c)' [--params JSON]  # one read-only statement, rows as TSV
uv run shuttle demo generate-sql --out data/finance.sqlite --force --dry-run
uv run shuttle demo store-questions --store data/company.rl --sql data/finance.sqlite --dry-run
```

The same seed and scale always give the same graph. A load is verified by node and
relationship counts and id-independent content hashes, and a mismatch leaves the target
untouched. Measured with seed 7 on an Apple-silicon Mac (build is pure Python; load is Relate
`UNWIND` batches):

| Scale | Nodes | Relationships | Store size | Generate (build + load) |
| --- | --- | --- | --- | --- |
| tiny (tests) | 626 | 1,130 | 0.6 MB | 0.1 s |
| small | 5,098 | 9,250 | 4.9 MB | 0.4 s |
| medium | 49,912 | 88,310 | 48 MB | 3.2 s |
| large | 292,991 | 503,800 | 102 MB | 19 s |

`demo setup` (load and verify the committed small dump, 0.15 MB) takes about 0.5 s. When
`data/demo/memory.jsonl.gz` is present it also loads the recorded memory of three named agents
into `data/memory.rl`, verified by content hashes. `uv run shuttle ui --demo` opens on a tour
of that memory (loaded into a temporary copy) and `uv run shuttle demo run` prints the same tour
before its ten replay steps. Both run with no key and no model call; the tour corrects and
renames on copies, and the shipped memory is not changed.
Questions (small): 483 over 107 shapes: 451 answerable over 75 shapes and 32 unanswerable.

## Developing

```sh
uv sync
uv run shuttle config show     # resolved backends, models and whether each key is set
uv run shuttle doctor --live   # also: does OpenRouter accept the key, and what may it still spend
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Tests use a scripted `FakeProvider` and stores in temporary directories: no network, no key.
An opt-in live check calls each model once or twice (well under one cent):
`SHUTTLE_LIVE=1 uv run pytest tests/test_live.py -s`. Setting both backends to `replay`
(`SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay`) serves recorded decisions
from a memory store and needs no key. A provider that is out of budget raises a one-line
`QuotaError` naming it; it is never retried in a loop and never recorded as a refusal. After a
change to a prompt, a decision state or `data/demo/script.json`, record the demo again
(`uv run shuttle demo record`): `tests/test_demo_run.py` replays the shipped recording.

## Layout

- `src/shuttle/contracts.py`: the frozen dataclasses every layer exchanges.
- `src/shuttle/config.py`, `cli.py`, `errors.py`: settings, the command line, typed errors.
- `src/shuttle/providers/`: the only place model APIs are called (`decide`, `generate`);
  `layered.py` adds recorded-first lookup and the on-disk decision cache.
- `src/shuttle/graph/`: the only place Cypher is written (store access, schema reader, value
  grounding, ledger, template registry store, plans, provenance, drift, retrieval, explorer).
- `src/shuttle/registry/`: template parsing, registration, shortlist, matching, slot filling.
- `src/shuttle/misspath/`: the writers (prompt, checks, repair, agreement).
- `src/shuttle/trust.py`, `compare.py`, `present.py`: the trust rule, result comparison, and
  outcomes as JSON.
- `src/shuttle/mcp_server.py`: the MCP server; `mcp_text.py`: its instructions and tool
  descriptions.
- `src/shuttle/session/`: `shuttle try` (see [session.md](session.md)): the agent loop, the
  in-process toolbox over the MCP tools, the tours, the terminal shell, and the page with its
  server (`web.py`, `page.html`); `cli_try.py`: the command.
- `src/shuttle/teach/`: teach mode (the miss brief, `run`, `remember`);
  `src/shuttle/graph/teach.py`: its Cypher; `cli_teach.py`: its commands.
- `src/shuttle/meanings/`: field meanings (profile, prompt, describe);
  `src/shuttle/graph/meanings.py`: their Cypher; `cli_meanings.py`: `describe`, `meanings`,
  `definitions`.
- `src/shuttle/findings/`: findings (`model.py` the contract, `flow.py` note, find, freshness
  and rerun, `present.py` the JSON shapes); `src/shuttle/graph/findings.py`: their Cypher;
  `src/shuttle/demo/findings_layer.py`: export and replay of a run's findings for the demo.
- `src/shuttle/blindspot.py`: pure reading of a stored query's comparisons with fixed values
  and the note wording; `src/shuttle/graph/blindspots.py`: `FILTERS`, `value_set` and the note
  per answer; `src/shuttle/graph/weave.py`: the weave, recall, second-opinion, since-corrected
  and frontier statements and `link_correction`; `src/shuttle/recall.py`: report, opinions,
  correct, recompute; `src/shuttle/cli_recall.py`: `recall` and `blindspots`;
  `src/shuttle/graph/readings.py`: the readings statements (`LOOKUP`, `ALTERNATIVE_TO`,
  `READS_AS`, `MEMBER_OF`); `src/shuttle/readings.py`: whose reading to serve, labels,
  `carry_values`.
- `src/shuttle/demo/`: the synthetic data generator, `scenario.py` (the ten demo steps) and
  `recording.py` (replay, live, record); `cli_demo.py`: `demo run`, `demo record`, `doctor`;
  `memory.py`: the recorded memory of three agents and the tour over it.
- `data/demo/`: the demo script and the recorded run, and `memory.jsonl.gz`, the recorded
  memory of three agents (`demo setup` loads it into `data/memory.rl`).
- `src/shuttle/explorer/`: the visual explorer (`server.py`, pure `views.py`, the one-file
  page `index.html`); `cli_ui.py`: `shuttle ui`.
- `src/shuttle/grammar/`: the optional slot grammar.
- `src/shuttle/plan/`: compound questions (decompose, run, replay, scoring) and `cross.py`
  (cross-store plans); `cli_plans.py`: their commands.
- `src/shuttle/targets/`: the `Target` protocol, the Relate and SQLite targets, the SQL
  reader, the store router and the schema map; `cli_targets.py`: `--sql` and the SQL demo
  commands.
- `src/shuttle/pipeline.py`: `ask`, `resolve`, `explain`, `correct`, `recompile`, `replay`.
- `src/shuttle/retrieve.py`, `text.py`, `matchlog.py`: the shortlist and search policy for
  stored queries, question tokens, and the record of how a match was made.
- `src/shuttle/evaluation.py`, `scripts/`: measurement (see [measurements.md](measurements.md)).

## Diagrams: the ask path and the memory graph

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
one path query over it. `FILTERS` and `CORRECTS` were added for blind-spot notes and recall:
`FILTERS` carries `constants`, `params`, `negated` and `at`, `CORRECTS` carries `by`, `note`
and `at`; `SchemaElement` gained `value_set` and `value_set_at` and `Template` gained
`filters_at`. They are additive, and the explorer's graph view, the recall page and "Not known
yet" read them. `Finding`, `Entity` and the flow relationships (`REACHED_BY`,
`FLOW_FOR`, `FLOW_STEP`, `READS`, `DERIVED_FROM`) hold what agents concluded and how
([`findings.md`](findings.md)):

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
    Template -->|FILTERS| SchemaElement
    Template -->|CORRECTS| Template
    Plan -->|PLANS| Question
    Plan -->|HAS_STEP| Step
    Step -->|ANSWERED_BY| Answer
    Step -->|DEPENDS_ON| Step
    Finding -->|RESTS_ON| Answer
    Finding -->|ABOUT| SchemaElement
    Finding -->|ABOUT| Entity
    Finding -->|ANSWERS| Question
    Finding -->|SUPERSEDES| Finding
    Finding -->|WRITTEN_BY| Agent
    Finding -->|REACHED_BY| Plan
    Plan -->|FLOW_STEP| Step
    Step -->|READS| SchemaElement
    Plan -->|DERIVED_FROM| Plan
    SchemaSnapshot -->|HAS| SchemaElement
    SchemaElement -->|PROPERTY_OF| SchemaElement
    SchemaElement -->|RENAMED_TO| SchemaElement
```

## Running live: keys, cost, cheaper writers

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
means were $0.00016 to $0.00061 per question (see [measurements.md](measurements.md)). A
first-time question that the writers answer cost about $0.0055 in the demo, and $0.0080 on
average over the 96 writer-answered questions of the measured cold start. A live demo run from
a fresh clone made 28 model calls and cost $0.1012 in 28 s with the Anthropic prompt cache
cold; most of that is prompt-cache writes, which a second run within minutes does not pay.

Live output differs from the recording wherever a model answers differently. The step that
expects an ambiguous question fails plainly if the writers happen to agree.

With only `OPENROUTER_API_KEY`, everything that needs no writer works live: the registry path,
refusals, store routing, compound questions over stored templates, and the two-store
measurement script. `uv run shuttle demo record` runs the scenario live and rewrites
`data/demo/`. Its calls go through an on-disk cache outside the repository
(`~/.cache/shuttle-demo`, spend cap $0.50), so recording again is free for calls already made.

## Searching templates, and embedders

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
([docs/measurements.md](measurements.md#two-stage-template-match-2026-12-09)).
The committed demo registry has 3 templates, so it never runs there.

## More than one store: a walkthrough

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

## Limits

- A plausible wrong query can be taught. One check of its result decides whether it is
  served, and that check judges plausibility, not truth: one taught query that counted
  tickets by a wider rule passed and was served twice at trust `medium`. Blind-spot notes and
  `recall` exist for this, and a note does not see every kind of mistake
  ([demo-memory.md](demo-memory.md)).
- Reuse needs recurring questions. About a third of reworded questions hit memory; on
  public benchmark questions with no repeats, almost none do.
- Everything measured is on one synthetic company. On a public graph (Northwind) the whole
  loop got 12 of 30 exactly right. No real users' questions were tested.
- Most numbers are a single run of a non-deterministic pipeline. No person checked answers.
- Two writers agreeing means a shared reading, not a correct one. A second opinion is
  another agent's reading, not ground truth.
- Who asked is recorded when the caller passes `caller` (every asking tool, `run`, `remember`,
  `resolve`) or, for `ask*`, when the MCP client names itself at initialize; otherwise it is
  not recorded.
- One `.rl` file admits one open connection: one process per memory store. The second store
  is SQLite only.
- Live asks on the page need two keys: decisions run on OpenRouter only, writers on
  Anthropic only.
