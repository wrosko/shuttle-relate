# Findings: an agent's conclusion, the steps that led to it, and whether it still holds

A single query is cheap for an agent to write again. What costs it many steps is a conclusion
that rests on several queries: which customers are at risk and why, what drove a spike in
tickets. shuttle's teach mode keeps such a conclusion in the memory graph together with the
answers it rests on and the ordered steps the agent took, so that another agent can find it,
check whether its supporting rows are still the same, and run the same steps again with one
thing changed.

This page says what is kept, how it is searched, what was measured, and where it falls short.

In short: an agent stores a conclusion with `note`: its text, the answers it rests on, and the
ordered steps it took, dead ends included (its flow). `find` searches findings with one Relate
statement (full-text, vector and graph lookups fused by rank) and returns each with its flow
and a freshness status, computed by running its queries again and comparing rows:
`supported`, `rows_changed` or `cannot_check`. `rerun` runs a flow again with one component
changed, with no model call and no write to the data. `why`, `impact` and `recall` list the
findings that rest on a field or a stored query. Steps 7 to 10 of `shuttle try` do this live.
Measured on 14 multi-step tasks and 42 follow-ons: with findings, follow-ons had 5 points more
facts right and took fewer tool calls, at about twice the cost, and `rerun` went nearly
unused (details below).

## What is deterministic and what is not

The parts described here that involve no model: deriving the fields a finding is about,
recording the flow, the freshness check, `rerun`, and the findings listed by `why`, `impact`
and `recall`. `note` and `find` embed text with the configured embedder (the local hash
embedder when none is configured); no chat model is called by any of them.

A finding's text is whatever the agent wrote. shuttle does not judge whether the conclusion
follows from the rows. For comparison: the check shuttle makes when an agent teaches a single
query (`remember`) is an independent model's judgment of the result. It is not an execution
against a second engine and not a probe of the data. Findings get no such check; they get
provenance and a freshness check instead.

## What is kept

```text
(:Finding {id, graph, title, text, kind, question, at})
    kind: finding | definition | route | dead_end
(:Finding)-[:WRITTEN_BY]->(:Agent)
(:Finding)-[:RESTS_ON {ord, row_count, rows_digest}]->(:Answer)
(:Finding)-[:ANSWERS]->(:Question)
(:Finding)-[:ABOUT {via}]->(:SchemaElement)      fields, derived from the answers' queries
(:Finding)-[:ABOUT]->(:Entity {label, key, name})-[:OF_LABEL]->(:SchemaElement)
(:Finding)-[:SUPERSEDES]->(:Finding)
(:Finding)-[:REACHED_BY]->(:Plan {kind: 'flow', method: 'noted', by})
(:Plan)-[:FLOW_FOR]->(:Question)
(:Plan)-[:FLOW_STEP]->(:Step {ord, text, origin, status, role, query, params,
                              row_count, rows_digest, detail, ruled_out})
(:Step)-[:ANSWERED_BY]->(:Answer)   (:Step)-[:READS]->(:SchemaElement)
(:Step)-[:ROUTED_TO]->(:Template)
(:Plan {method: 'rerun'})-[:DERIVED_FROM {by, at, changed}]->(:Plan)
(:Attempt {query, params, reason, detail, question})-[:TRIED_BY]->(:Agent)
```

`Answer`, `Question`, `Query`, `Template`, `SchemaElement`, `Agent`, `Plan` and `Step` are the
labels the memory graph already had. A flow is a `Plan` with `Step` nodes on relationship
types of its own (`FLOW_FOR`, `FLOW_STEP`), so the statements that list, replay and count
compound plans read what they read before findings existed.

Three things are read along the graph each time and never stored on the finding:

- whether it is superseded (another finding has `SUPERSEDES` to it);
- whether something under it changed (a stored query one of its answers came from was
  corrected, or a field one of its queries reads is gone from the schema);
- its freshness (below).

An `Entity` is a pointer to a specific thing the agent named (label, key, display name). No
row of the data store is copied into the memory graph.

The contract in code is `src/shuttle/findings/model.py`: frozen dataclasses with no I/O
(`Finding`, `Support`, `Flow`, `FlowStep`, `Freshness`, `Check`, `Hit`, `Filters`, `Noted`,
`Rerun`, `StepRun`, `StepOverride`, `FindingSettings`). All Cypher is in
`src/shuttle/graph/findings.py`, and every value is a parameter.

## The flow

A step of a flow has:

| Field | Meaning |
| --- | --- |
| `step` | its place in the order the agent ran things |
| `query`, `params` | what was run, kept on the step so it can be run again |
| `purpose` | one line on what the step was for: the agent's own (`purposes` of `note`), else the question the run was recorded under, else "reads Customer, Ticket.status, ..." derived from the query. No model writes it. |
| `outcome` | `rows`, `empty`, `error` or `refused`, with the row count and the rows digest |
| `role` | `support` (the finding cites this answer), `explored` (it returned rows the agent did not cite), `dead_end` (it returned nothing, failed, or was refused, and was not cited) |

The flow is traced by the `caller` id. It holds the answers the finding cites, plus the same
caller's other recorded runs from its first step on the finding's question, not reaching back
past its previous finding and capped at 30 steps. A query that fails in `run` is kept as an
`Attempt` when the caller gave its id and a question, so it can appear as a dead end. An agent
that passes no `caller` gets a flow of its cited answers only.

## Tools and commands

Served in teach mode (`shuttle mcp` with `SHUTTLE_MISS=teach`); each has a command of the same
name. Full parameter tables are in [`mcp.md`](mcp.md).

```text
note(text, title, kind="finding", answer_ids, question="", entities, purposes,
     supersedes="", caller="", dry_run=False)
find(question="", fields, labels, entities, agent="", kind="", since="",
     ruled_out=False, caller="", check=True, limit=5)
rerun(id, overrides, params, replace, from_step=1, caller="", dry_run=False)
```

Each command also takes `--store GRAPH.rl` (the data, opened read-only) and `--ledger MEMORY.rl`
(or `$SHUTTLE_LEDGER`); they are left out here to keep the lines short.

```sh
uv run shuttle note "TEXT" --title "TITLE" --answer ANSWER_ID --answer ANSWER_ID --caller me
uv run shuttle find "why did support tickets jump in October" --caller me
uv run shuttle rerun FINDING_ID --replace 2026-10-01T00:00:00=2026-04-01T00:00:00 --dry-run
uv run shuttle findings list
uv run shuttle findings show FINDING_ID
uv run shuttle why FINDING_ID          # the paths from the finding to the fields
uv run shuttle impact Ticket.opened_at # also lists the findings that rest on it
uv run shuttle recall TEMPLATE_ID      # also lists the findings resting on its answers
```

`rerun` never writes to the data store. Without `--dry-run` it records the new run in the memory
store, as a flow derived from the one it ran.

Every writing command has `--dry-run`. On a miss, `ask` adds up to three findings to its brief
under the key `findings`, each with its freshness; the key is absent when none shares at least
half of the question's words.

## Try it offline

`uv run shuttle demo setup` writes `data/memory-findings.rl` beside the recorded memory: a copy
of it with three findings from `data/demo/findings.json`. That file was exported from the memory
store of a benchmark run in which a `claude-haiku-5-5` agent investigated and called `note`
(`scripts/export_findings_layer.py`; the file's `about` block names the model and the command).
Setup replays it with no model call: each step is run again on `data/company.rl`, then the
finding is stored as the agent wrote it. Nothing in it was written or edited by hand. None of
the commands below needs a key.

```sh
export SHUTTLE_LEDGER=data/memory-findings.rl
uv run shuttle findings list
uv run shuttle find --store data/company.rl "which customers with unpaid invoices also have tickets waiting"
uv run shuttle find --store data/company.rl "escalated tickets" --ruled-out
uv run shuttle rerun --store data/company.rl FINDING_ID --dry-run --replace overdue=paid
uv run shuttle ui --demo        # More, then Findings
```

The first `find` returns the churn risk finding on top (it shares under half of the question's
words, so this command marks it near the question, not about it; an agent's `find` asks the
judge; `reached by` lists the arms that found it), with its flow:

```text
  flow 0f679b12:
    1. Ticket status values: closed, open, pending, resolved; no escalated status: 4 rows
    2. Count tickets with an escalated tag by status: empty [dead end]
    3. Active customers with overdue invoices and open/pending tickets, with amounts and ARR: 3 rows
```

The `rerun` runs the three steps again, read-only, with `overdue` swapped for `paid` in the one
step that mentions it:

```text
would run flow 0f679b12; changed: step 3: text overdue -> paid
  1. Ticket status values: closed, open, pending, resolved; no escalated status: 4 rows, same rows as recorded
  2. Count tickets with an escalated tag by status: 0 rows, same rows as recorded
  3. Active customers with overdue invoices and open/pending tickets, with amounts and ARR: 8 rows, not compared
2 of 2 compared steps match the record
```

Step 3's purpose line still says "overdue": `rerun` changes the query, not the agent's words.
Ids differ on every setup, since the layer is replayed.

## `find` is one statement

`find` sends one Cypher statement to Relate. Its outline:

```cypher
CALL {
  // text: full-text over the finding's title, text and question
  MATCH (f:Finding) SEARCH f IN (FULLTEXT INDEX finding_text FOR $qtext LIMIT $k) SCORE AS s
  WHERE <the structural filters: graph, kind, since, agent, not superseded, fields, labels,
         entities, ruled_out>   // in every arm, before it is cut to k
  ...
  RETURN fs[r] AS f, $w_text / ($c + r + 1) AS part, 'text' AS arm
  UNION ALL
  // fields: schema elements the question names, then the findings about them
  MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $ke) SCORE AS es
  MATCH (f:Finding)-[:ABOUT]->(:SchemaElement)-[:PROPERTY_OF]->{0,1}(e)
  ...
  UNION ALL
  // entities: the specific things a finding names
  MATCH (n:Entity) SEARCH n IN (FULLTEXT INDEX entity_text FOR $qtext LIMIT $ke) SCORE AS es
  MATCH (f:Finding)-[:ABOUT]->(n)
  ...
  UNION ALL
  // questions: wordings of the questions a finding answers or its answers were given for
  MATCH (q:Question) SEARCH q IN (FULLTEXT INDEX question_text FOR $qtext LIMIT $kq) SCORE AS s
  MATCH (q)-[:GOT]->{0,1}()<-[:ANSWERS|RESTS_ON]-(f:Finding)
  ...
  UNION ALL
  // vector: the question's embedding against the findings' (of the same model, over a floor)
  MATCH (f:Finding) SEARCH f IN (VECTOR INDEX finding_vec FOR $qvec LIMIT $k) SCORE AS s
  WHERE f.embedding_model = $embedding_model AND <the structural filters>
  WITH f, s WHERE s >= $vector_min
  ...
  UNION ALL
  // session: fields and stored queries of the caller's latest answers, then the findings
  // whose flow steps read the same fields or used the same stored queries
  MATCH (:Agent {name: $caller})<-[:ASKED_BY]-(a:Answer)
  WITH a ORDER BY a.at DESC LIMIT $ks
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:TOUCHES|INSTANCE_OF]->(n)
  MATCH (n)<-[:READS|ROUTED_TO]-(:Step)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(f:Finding)
  ...
  UNION ALL
  // dead_ends: steps that led nowhere (what was tried, the query, why it failed)
  MATCH (s:Step) SEARCH s IN (FULLTEXT INDEX dead_end_text FOR $qtext LIMIT $kq) SCORE AS ss
  MATCH (s)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(f:Finding)
  ...
}
WITH f, sum(part) AS score, collect(DISTINCT arm) AS matched
RETURN score, matched, f.title, f.text, ...,
       COLLECT { ... } AS rests_on,     // each answer, its query, values and rows digest
       COLLECT { ... } AS fields,       // by path, with whether each is still in the schema
       COLLECT { ... } AS changed,      // a corrected stored query or a removed field under it
       COLLECT { ... } AS flow,         // the ordered steps, and the reruns derived from it
       COLLECT { ... } AS shares_steps  // other findings whose flows used the same stored query
ORDER BY score DESC LIMIT $top
```

Each arm ranks findings and gives `weight / (c + rank + 1)`; the parts are summed (reciprocal
rank fusion). `matched` names the arms that reached each finding. The weights
(`FindingSettings`) are 1.0 for text, vector, entities and questions and 0.25 for fields,
session and dead ends, with `c` = 10. They started at 0.5 and `c` = 60 and were changed after the
first benchmark run, using the follow-ons of tasks I01 to I05 only (see the measurement below).

The structural filters are applied inside each arm (a WHERE right after a `SEARCH` is applied by
the index search before its LIMIT), so a finding that passes them is not lost behind `k`
findings that do not. The vector arm is left out when the question has no vector, the session
arm when there is no caller. The vector arm reads only the findings embedded by the question's
model, so a store that mixes embedders keeps the arm for the rest.

The vector arm has a floor. Relate's vector score is (1 + cosine) / 2; with an embedding model a
finding under a cosine of 0.3 (`FindingSettings.vector_min_cos`) is not a vector match. That
value was not tuned on anything: it is set low so that a reworded question still passes. With
the hashed bag-of-words embedder (the fallback; `bench/` installs shuttle without the `embed`
extra, so the benchmark below ran with it) cosine says little, so instead a finding reached by
the vector arm alone is dropped when it shares no word with the question. Before the floor,
any question returned the stored findings once they had vectors. A question can still reach a
finding through the fields arm when its words match a field the finding is about: on the demo
memory, "quarterly revenue by region" matches `Customer.region` and `Customer.arr` and returns
the churn risk finding.

Output on the memory store of a pilot run (two findings written by a Haiku agent; shortened).
It was taken before the words test: `find` from the CLI now marks both findings "near the
question, not about it by its words"; the agent's `find` asks the judge, which accepted the
first in one run (p 0.88):

```text
$ uv run shuttle find "why did support tickets jump in October" --caller analyst-c
finding 84f57845: "October 2026 ticket spike: volume, driving incident INC-0054, and top product"
  by analyst-a at 2026-12-10T00:01:49; current
  freshness: supported (all 6 queries it rests on return the rows they returned then)
  reached by: fields, questions, text, vector; shares 40% of the question's words
  rests on 67f3b76c (2 rows): MATCH (t:Ticket) WHERE t.opened_at >= localdatetime('2026-09-01...
  ...
  flow 53ae141c:
    1. Ticket counts per month Sep and Oct 2026: 2 rows
    2. Incidents linked to October tickets and counts: 2 rows
    3. October tickets by product: 5 rows
    4. Cause deployment and affected service for INC-0054 and INC-0055: 2 rows
    5. Tickets of INC-0054 in October with products: 9 rows
    6. Postmortem for INC-0054: 1 rows
finding 3608c66e: "At-risk active customers: overdue invoice plus open/pending ticket"
  freshness: supported (all 4 queries it rests on return the rows they returned then)
  reached by: fields, questions, text, vector; shares 20% of the question's words
  ...
```

## Which findings are about the question

A fused list always has a top hit, so being returned says nothing about being on the question.
Each hit carries `on_question`. Only those count as `found`; the others are returned under
`nearby` with their title and how they were reached, not their text, and an agent session says
"nothing on this question; N on a nearby subject". A hit selected by filters alone is on the
question by definition.

Two tests, in order (`findings/flow.py`, `on_question` and `_judged`):

1. Words. The question's words (stop words and a final "s" dropped) against the finding's own
   wording: its title, its question, the questions of the answers it rests on, and its entity
   names and keys; not its text. A one-word question needs that word; otherwise at least two
   shared words, and either all but one of the question's words or at least five and 30% of
   them (`FindingSettings.on_question_words`, `on_question_share`).
2. A judge, in the agent-facing MCP `find` only. For the first two hits
   (`FindingSettings.judge`) the decision model is asked whether the finding answers the
   question (NOUL `finding_fits`, recorded as a decision like every other judgment); p of at
   least 0.5 (`judge_min`) is on the question, and the verdict replaces the one by words. It
   stops at the first accepted hit. A finding written for the same question is accepted without
   a call; a declined answer leaves the verdict by words; a provider error stops judging. The
   CLI `find` and the miss brief of `ask` use words only (the CLI prints the near ones too,
   marked).

Measured on 45 pairs from an off-script QA run of `shuttle try` (NTSB, company and retail data):
a question and a finding `find` returned for it, labelled about the question or not by the
Claude Code session that made the change (not by a person). They are in
`tests/test_findings_floor.py`.

| Test | about the question, kept | not about it, kept |
| --- | --- | --- |
| hashed embedder cosine (question against title, text and question) | related 0.39 to 0.64 | unrelated up to 0.56: no floor separates them |
| words | 9 of 9 | 2 of 36 (gliders against a helicopter count; open tickets against the escalated-ticket guess) |
| judge (`google/gemini-decision-1`, one run, 46 calls, $0.0014) | 10 of 11 (p 0.84 to 0.99) | 0 of 36 (p 0.01 to 0.13) |

The judge's miss, "What share of accidents had substantial damage?" (p 0.30) against a
conclusion that states the count, passes the words test. The judge's row includes two rewordings
the words test misses: the company tour's "Where is the overdue money concentrated?" (one shared
word with its conclusion; p 0.86) and "why did support tickets jump in October" (p 0.88). The
words thresholds were chosen on the NTSB pairs and benchmark tasks I01 to I05 (follow-on
question against parent question: 15 of 15 kept, 15 of 195 unrelated kept) and read on the rest
(company and retail pairs: 3 of 3 and 1 of 15; I06 to I14: 25 of 27 and 18 of 351). The real
embedder (model2vec) is not installed in the environment where this was measured, so its cosine
was not measured. Reproduce: `uv run pytest tests/test_findings_floor.py` (words and hashed
cosine, no model); `SHUTTLE_LIVE=1 uv run pytest tests/test_findings_floor.py -k live -s` (the
judge, about $0.002).

The judge adds up to two decision calls to an agent's `find` when the words test does not
settle it. In the live check of this change, a `find` that asked the judge and accepted took
2.5 to 3.1 s in the session's timeline, against 1.5 to 2.5 s for a `find` with nothing stored.

## Freshness

Nothing about freshness is stored. `RESTS_ON` carries the digest of the rows each answer
returned when the finding was written. `find` (for the findings it returns, at most 5 findings
and 8 queries each) runs those queries again, read-only, with a row cap of 200
(`FindingSettings.check_row_cap`, raised to the rows recorded then when those were more) and a
5 second timeout, and compares:

| Status | Meaning |
| --- | --- |
| `supported` | every query returns the rows it returned then |
| `rows_changed` | at least one does not, or now returns more rows than the cap; `checks` names it with the row counts then and now |
| `cannot_check` | no digest (the result was cut at the row cap when it was recorded), the query no longer runs, or not all queries were checked |
| `not_checked` | `check` was off |

For an answer that was recomputed after its stored query was corrected, the correcting query
is the one run. Limits: the digest ignores row order, so rows that only changed places still
read `supported`; `ORDER BY ... LIMIT` over tied rows can read `rows_changed` if the store
returns another of the tied rows; a list inside a row (from `collect`) is compared in order, so
a query that collects without ordering can read `rows_changed` when only that order differs;
only the first five results of a `find` are checked, the rest read `not_checked`; and `supported` says the rows are the same, not that the
conclusion was right.

## `rerun`: the same investigation with one component changed

`rerun` runs the recorded steps again in order. As is, it reports per step whether the rows
match the recorded digest. To rework a flow: `params` replaces a named value in every step
that has it, `replace` swaps a value the author wrote into the queries (a whole quoted string
or number; never a label, property, alias, keyword, the number after LIMIT or SKIP, or part of a
longer value) and the equal parameter values, and `overrides` changes one step (other values,
another read-only query, or a stored query swapped in). All swaps are made in one pass, so they
do not chain, and a new string is written back with its quotes escaped. A `params` name or a
`replace` value that no step that runs has is an error, raised before anything runs; for a value
inside a longer one, the error names the values that contain it. A step recorded as an error or
a refusal is skipped unless `overrides` changes it. A changed step is not compared with the
record. A finding or flow of another graph than the one queried is refused.
Unless it is a dry run, the run is recorded as a new flow with `DERIVED_FROM` to the original,
attributed to the caller. A dry run runs the steps read-only and records nothing.

On the demo memory (`SHUTTLE_LEDGER=data/memory-findings.rl`, `--store data/company.rl`), the
October ticket spike finding, moved six months back. The queries compare `t.opened_at` with
`localdatetime('2026-10-01T00:00:00')`, so the whole value is given; `--replace
2026-10-01=2026-04-01` is refused with "values that contain it: '2026-10-01T00:00:00'":

```text
$ uv run shuttle rerun 8267c6f2 --replace 2026-10-01T00:00:00=2026-04-01T00:00:00 \
      --replace 2026-11-01T00:00:00=2026-05-01T00:00:00 \
      --replace 2026-09-01T00:00:00=2026-03-01T00:00:00 --dry-run
would run flow 7fbafc9d; changed: step 1: text 2026-09-01T00:00:00 -> 2026-03-01T00:00:00, ...
  1. Monthly ticket counts Sep vs Oct 2026: 2 rows, not compared
  2. Incidents linked to October tickets: 2 rows, not compared
  3. October tickets by product: 5 rows, not compared
  4. Cause of INC-0054 (deployment, service, affected): 1 rows, same rows as recorded
  5. September tickets linked to incidents for context: 1 rows, not compared
1 of 1 compared steps match the record
```

The example shows the limit as well: step 4 names an incident found in step 2, and a swap of
the month does not know that. The agent has to read step 2's new rows and override the
later steps. `rerun` does not carry a value from one step's rows into the next.

## Dead ends

Steps with role `dead_end` have a full-text index of their own over the step's purpose, its
query and why it led nowhere. `find` searches it with the rest, and `ruled_out: true`
(`--ruled-out`) keeps only findings of kind `dead_end` and findings whose flow has such a step.
A failed query that was never followed by a `note` belongs to no flow and is not found. A run
that returned nothing and that the agent cited as support ("there is no such status") is a
support, not a dead end.

## Findings in `why`, `impact` and `recall`

- `why FINDING_ID`: the finding and every path from it through its answers and their queries
  to the fields those read. `why ANSWER_ID` lists the findings resting on that answer.
- `impact ELEMENT`: adds the findings that rest on a query reading the element.
- `recall TEMPLATE_ID`: adds the findings resting on an answer of the stored query. After a
  correction each is marked "stored query corrected", found by following the graph from the
  finding to the `CORRECTS` relationship. `recall --recompute` then runs the correcting query
  with the carried-over values and reports, per finding, whether its supporting rows are the
  same. The finding's text is never rewritten; an agent replaces it with a new `note` that
  `supersedes` it.

## Three statements over findings

Run against a memory store that has findings, with any Relate client.

Findings that rest on a field, by path:

```cypher
MATCH (e:SchemaElement {graph: 'company', name: 'Ticket.opened_at'})
MATCH (e)<-[:TOUCHES]-(:Query)<-[:FROM_QUERY]-(a:Answer)<-[:RESTS_ON]-(f:Finding)
RETURN f.title AS finding, count(DISTINCT a) AS answers
```

Findings whose flows read the same fields (flow shape, no text involved):

```cypher
MATCH (f:Finding)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(:Step)-[:READS]->(e:SchemaElement)
      <-[:READS]-(:Step)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(o:Finding)
WHERE f.id < o.id
RETURN f.title AS a, o.title AS b, count(DISTINCT e) AS shared_fields
ORDER BY shared_fields DESC
```

Flows that were run again, by whom and with what changed:

```cypher
MATCH (n:Plan {kind: 'flow'})-[d:DERIVED_FROM]->(:Plan)<-[:REACHED_BY]-(f:Finding)
RETURN f.title AS finding, d.by AS rerun_by, d.at AS at, d.changed AS changed
ORDER BY at
```

## What was measured

These figures predate the split of `find`'s results into `findings` and `nearby` (see "Which
findings are about the question"): the benchmark arms read `findings` only, so its "right
finding returned" counts and costs per follow-on may differ now and were not measured again.

The benchmark is in [`bench/`](../bench/README.md) ("Investigation set and findings"). 14
investigation tasks on the synthetic company graph, each with 4 to 6 rubric facts (65 in all)
whose values come from verified Cypher, and three follow-ons per task (42, 161 facts): the same
task reworded, a narrower adjacent question, and the task with one component changed (another
month, segment, tier or product). Three arms, same model, same turn cap:

- A, plain: the full schema and a read-only query tool. Every task starts from nothing.
- B, teach: shuttle's teach tools without findings; follow-ons run on the memory of the parent run.
- C, findings: phase 1 (caller `analyst-a`) investigates the 14 tasks and calls `note`; phase 2
  (caller `analyst-b`) gets the follow-ons with `find`, `rerun` and `run`, and no `note`.

A Haiku judge marks each rubric fact present or not in the final answer, strictly. Haiku arms A
and C were run twice; B and the Sonnet arms once. Figures are facts right over facts asked.

| `claude-haiku-5-5` | tasks | facts right | tool calls | turns | USD per task | wall s |
| --- | --- | --- | --- | --- | --- | --- |
| A plain, parent tasks (2 runs) | 28 | 114/130 (88%) | 5.9 | 4.3 | 0.0026 | 12.4 |
| B teach, parent tasks | 14 | 55/65 (85%) | 2.6 | 3.2 | 0.0176 | 22.9 |
| C phase 1, parent tasks with `note` (2 runs) | 28 | 116/130 (89%) | 5.5 | 5.0 | 0.0041 | 18.3 |
| A plain, follow-ons (2 runs) | 84 | 279/322 (87%) | 5.3 | 4.4 | 0.0022 | 11.2 |
| B teach, follow-ons | 42 | 132/161 (82%) | 3.5 | 3.9 | 0.0082 | 17.1 |
| C phase 2, follow-ons (2 runs) | 84 | 295/322 (92%) | 4.1 | 3.1 | 0.0044 | 11.0 |

| `claude-sonnet-5-5` | tasks | facts right | tool calls | turns | USD per task | wall s |
| --- | --- | --- | --- | --- | --- | --- |
| A plain, parent tasks | 14 | 59/65 (91%) | 4.9 | 4.4 | 0.0320 | 11.8 |
| C phase 1, parent tasks with `note` | 14 | 56/65 (86%) | 4.9 | 5.7 | 0.0613 | 20.7 |
| A plain, follow-ons | 42 | 131/161 (81%) | 4.6 | 4.1 | 0.0276 | 10.1 |
| C phase 2, follow-ons | 42 | 139/161 (86%) | 2.8 | 2.9 | 0.0502 | 9.2 |

Follow-ons by type (facts right; Haiku is two runs):

| | reworded | adjacent | changed |
| --- | --- | --- | --- |
| Haiku A | 115/130 (88%) | 50/66 (76%) | 114/126 (90%) |
| Haiku C | 114/130 (88%) | 59/66 (89%) | 122/126 (97%) |
| Sonnet A | 52/65 (80%) | 25/33 (76%) | 54/63 (86%) |
| Sonnet C | 58/65 (89%) | 25/33 (76%) | 56/63 (89%) |

What that says, plainly:

- With findings, follow-ons had more facts right (5 points for both models) and needed fewer
  tool calls (4.1 against 5.3 for Haiku, 2.8 against 4.6 for Sonnet). The two Haiku runs of each
  arm were 138 and 141 for A, 143 and 152 for C, out of 161. The direction is the same in every
  comparison, and the size is a handful of facts per run, so treat it as modest.
- It cost about twice as much per follow-on ($0.0044 against $0.0022 for Haiku, $0.050 against
  $0.028 for Sonnet). `find` returns up to five findings with their flows and supporting queries,
  and all of it goes into the agent's context. Writing the finding in phase 1 cost 1.6 to 1.9
  times a plain parent task. On a graph this small and well named, a cache of conclusions did
  not save money at any point; what it bought was fewer steps and somewhat better answers.
- B, the single-query memory, did worse than plain on these multi-step tasks (82% against 87%)
  at about four times the cost, and only 7 of 42 follow-ons got an answer from memory. A stored
  query is the wrong unit for an investigation; that is the reason findings were built.

How the findings were used in phase 2, from the recorded tool calls:

| | n | right finding on top | right finding returned | `rerun` called | recorded steps run again as they were | steps run with other values | wrote its own queries only |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Haiku (2 runs) | 84 | 78 | 81 | 1 | 13 | 3 | 67 |
| Sonnet | 42 | 37 | 42 | 4 | 2 | 1 | 35 |

`find` was the first call in all 126 follow-ons. The three Haiku follow-ons with no right
finding belong to one task whose phase 1 agent never called `note`. Reuse of a flow was the
exception: in four of five follow-ons the agent read the finding and its queries and then wrote
its own (2.1 own queries per task for Haiku, 0.9 for Sonnet). On the changed follow-ons, where
`rerun` with one component replaced was meant to fit best, Haiku called it 0 times in 28 and
Sonnet once in 14; three Haiku tasks and one Sonnet task ran a recorded step again with other
values through `run`. So the flow was useful to read, and the tool for running it again with one
thing changed went nearly unused by these agents. A flow that is run again as recorded did not
score better than writing new queries (41/46 against 236/256 facts for Haiku).

### A stale finding

Five updates were applied to a copy of the data (two tickets closed, an invoice paid, a
deployment's status changed, a second on-call engineer added, a subscription set to
auto-renew). They change the answers behind 8 of the 14 findings. Phase 2 was then run on the
copy, twice, with the phase 1 findings as written before the change.

- Every stored finding whose answers changed was shown as `rows_changed` (8 of 8 in one run, 7
  of 7 in the other, where one task had no finding). Of the
  6 whose rubric facts did not change, 5 read `supported` and 1 read `rows_changed`: its
  supporting queries count tickets by status, so its rows did change although none of the
  facts asked about did. The flag is about rows, not about the conclusion.
- 68 changed facts were asked across the affected follow-ons of the two runs. In none did an
  answer give the old value without the new one. In 20 the answer gave the new value and also
  said what the finding had said before and why it no longer holds.
- Facts right on the changed data: 300/322 (93%), against 295/322 on the unchanged data.

There was no run with the freshness status hidden, so this shows that agents given the flag
were not misled, not how many would have been without it.

### Judge check

30 model judgments were drawn at random, 15 judged present and 15 judged absent, and read by
hand without seeing the judge's verdict (by the Claude Code session that built this, not by a
person). 29 agreed. On the one that differed the judge was the stricter and, on a second read,
the correct one (the answer gave an amount but not the count the fact also states). An earlier
version of the judge allowed too few output tokens and left most verdicts empty; every figure
here is from the corrected judge, and a reply without a verdict is now asked again.

### What was tuned on which tasks

- Tasks I01 and I02 were used while the tools and the benchmark prompts were written (a pilot
  with two tasks; the `replace` argument of `rerun` came from it).
- After the first full run, the ranking weights of `find` were changed using the follow-ons of
  I01 to I05 only. On the first run the right finding was on top in 39 of 84 follow-ons; with
  the new weights 78 of 84 (I01 to I05: 14/30 to 30/30; I06 to I14, not used for the change:
  25/54 to 48/54). Accuracy did not move (297/322 before, 295/322 after): the right finding was
  already somewhere in the five results in both.
- The rubric facts and gold queries of I06 to I14 were never looked at for tuning. Facts right
  on those follow-ons: A 171/192, C 183/192. On I01 to I05: A 108/130, C 112/130.
- The Sonnet phase 1 agent called `note` in only 4 of 14 tasks on its first run. A one-time
  reminder was added to the runner (a first `submit_answer` without a `note` is answered with
  "call note first") and Sonnet's findings arm was run again; 13 of 14 notes needed it. The
  Haiku runs predate the reminder (27 of 28 noted without it). The first Sonnet run is not in
  the table.
- After the measurements, a cold review led to changes the runs did not have: three lines added
  to the tool descriptions, `rerun` refusing a value name that matches no step, and a rerun's
  steps no longer read as part of its caller's next flow.
- A second review led to more changes the runs did not have, and the benchmark was not run
  again with them: `find` applies its filters inside each arm, drops a finding reached by the
  hashed vector arm alone that shares no word with the question, and reads vectors per model;
  `replace` swaps whole values only and refuses one that matches nothing; freshness reads at
  least the rows recorded then; `rerun` and the freshness check refuse a finding of another
  graph. The ranking change could move the "right finding on top" counts above in either
  direction; it was not measured.

## Where it falls short

- Cost. Reading findings costs more tokens than it saves on a clean, small graph. `find`
  returning five full findings is the main cause; a shorter first reply with the flow fetched on
  request would cut it and was not built.
- `rerun` went nearly unused. Agents that can write a query prefer to write one. The reruns in
  the measurement are too few to say whether it helps when used.
- Retrieval by flow shape did not earn its place in ranking. Alone, the arm that ranks findings
  by the fields the caller has just queried put the right finding between 4th and 14th on the
  development tasks; it now weighs a quarter of the text arms. The path statements over flows
  (which findings read the same fields, what was ruled out) work and are in
  [`memory-queries.md`](memory-queries.md), but the measurement does not show them improving `find`.
- Freshness is coarse. It compares rows of the supporting queries. It flags a finding whose rows
  changed in a way that does not touch its conclusion, cannot check a result that was cut at the
  row cap when it was recorded, and says nothing about whether the conclusion was right when
  written.
- A finding is as good as the agent that wrote it. Nothing checks that the text follows from
  the rows. In the pilot one agent attached its `purposes` lines to the wrong answers; the flow
  showed the mismatch and nothing stopped it.
- A non-dry `rerun` records its steps as answers under the flow's original question, including a
  step whose query was changed. The recorded flow says what was changed; the answer on its own
  does not.
- `replace` swaps whole values only. A month inside a timestamp needs the whole timestamp, a
  value the query builds (`'2026-' + m`) cannot be swapped, and from the command line it cannot
  swap text that contains `=`.
- The flow is attributed by the `caller` id an agent passes. Two agents passing the same id
  would have their steps mixed; over MCP a flow is traced only when `caller` is given.
- One synthetic graph, two models, one or two runs per condition, a model judge. No person has
  used this.
