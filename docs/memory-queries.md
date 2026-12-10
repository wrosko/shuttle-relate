# Queries over the memory graph

shuttle keeps everything it decides in one Relate graph (the memory store): questions,
answers, the queries behind them, stored templates, every model judgment, the schema elements
a template uses, definitions and who set them. The first five statements read that graph
directly. Each was run against the memory store the offline demo leaves behind; the result
noted under each is what that store returned.

To get the same store (no key, no network):

```sh
uv run shuttle demo setup
uv run shuttle demo run --workdir /tmp/shuttle-demo        # keeps /tmp/shuttle-demo/memory.rl
uv run shuttle definitions set "overdue invoice" \
    "an invoice whose status is overdue: billed, past its due date and not paid" \
    --graph company --by dana --reads Invoice.status,Invoice.amount \
    --ledger /tmp/shuttle-demo/memory.rl
```

The third command adds one definition so query 3 has something to find. Open the store with
any Relate client (`relate.connect(database="/tmp/shuttle-demo/memory.rl")` in Python); one
connection at a time.

## 1. Why: every path from an answer to what it rests on

```cypher
MATCH (a:Answer {status: 'answered', path: 'registry'})
WITH a ORDER BY a.at DESC LIMIT 1
MATCH p = (a)-[:USED|FROM_QUERY|INSTANCE_OF|USES|PROPERTY_OF]->{1,4}(n)
RETURN [x IN nodes(p) |
        labels(x)[0] + ' ' + coalesce(x.name, x.canonical, x.slot, x.text, x.id)] AS path
```

The latest answer served from a stored template: its decisions (`USED`), its query
(`FROM_QUERY`), the template (`INSTANCE_OF`), and the labels, relationship types and
properties the template reads (`USES`, `PROPERTY_OF`). On the demo store the paths end at
`Decision template`, `Decision param-team`, the `Query` text and schema elements such as
`SchemaElement Employee.active`. `shuttle why ANSWER_ID` prints the same trail as one record.

## 2. Everything resting on a field

```cypher
MATCH (e:SchemaElement {graph: 'company', name: 'Invoice.status'})<-[:USES]-(t:Template)
OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)<-[:GOT]-(q:Question)
RETURN t.canonical AS template, count(DISTINCT a) AS answers,
       collect(DISTINCT q.text)[..3] AS asked_as
```

Demo store: one template ("Which customers have overdue invoices, and how much does each
owe?", the query finance-bot taught), one answer served from it. This is what a rename of
`Invoice.status` would reach; `shuttle impact Invoice.status --graph company` adds plans and
a label's properties.

## 3. Everything resting on a definition, and who set it

```cypher
MATCH (d:Definition {name: 'overdue invoice', current: true})-[s:SET_BY]->(who:Caller)
OPTIONAL MATCH (d)-[:READS]->(e:SchemaElement)<-[:USES]-(t:Template)
OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)
RETURN d.text AS definition, who.id AS set_by, s.at AS set_at,
       collect(DISTINCT e.name) AS reads, collect(DISTINCT t.canonical) AS templates,
       count(DISTINCT a) AS answers
```

Demo store: set by `dana`, reads `Invoice.status` and `Invoice.amount`, one template and one
answer rest on it. `shuttle definitions show "overdue invoice" --graph company` (or
`shuttle impact "overdue invoice" --definition --graph company`) runs the fuller statement:
it also follows `RELIES_ON` (templates approved while the definition stood), plans, and
`SUPERSEDES` to every earlier definition with who had set that.

## 4. Templates by how often they were served (never reused first)

```cypher
MATCH (t:Template)
RETURN t.id AS template, t.canonical AS question, t.proposed_by AS written_by,
       COUNT { (t)<-[:INSTANCE_OF]-(:Query) } AS served
ORDER BY served, t.at
```

Add `WHERE NOT EXISTS { (t)<-[:INSTANCE_OF]-(:Query) }` after the `MATCH` to keep only the
ones never served. Demo store: three templates, served 1, 1 and 7 times (one of them written by
`agent:finance-bot`), so the filtered form returns no row there.

## 5. Differently worded questions that resolved to the same stored query

```cypher
MATCH (q1:Question)-[:GOT]->(:Answer)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(t:Template)
      <-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer)<-[:GOT]-(q2:Question)
WHERE q1.text < q2.text
OPTIONAL MATCH (q1)-[:GOT]->(:Answer)-[:ASKED_BY]->(g1:Agent)
OPTIONAL MATCH (q2)-[:GOT]->(:Answer)-[:ASKED_BY]->(g2:Agent)
RETURN t.canonical AS stored_query,
       collect(DISTINCT [q1.text, g1.name, q2.text, g2.name])[..5] AS asked_as_and_by
```

Demo store: the template "What is the current headcount per role in Data Pipeline?" (asked
by support-bot) also answered "Break down the active Support Tier 1 team by role." (asked by
finance-bot) and the two sub-questions of a compound question about the Identity and Billing
Systems teams, which have no agent recorded. `(:Answer)-[:ASKED_BY]->(:Agent)` is written by
the demo, the explorer and the `run` tool; the MCP `ask` tool takes no caller name, so a
question asked through it has no agent.

## The recorded memory and the statements 6 to 11

Statements 6 to 11 are the ones behind the explorer's graph, recall page, second opinions
and "Not known yet" page. They run against the recorded demo memory of three named agents.
`uv run shuttle demo setup` loads it into `data/memory.rl` (from `data/demo/memory.jsonl.gz`),
and it already holds the `FILTERS` links and the `value_set` lists that blind-spot notes need,
so `shuttle blindspots` does not have to be run first. They are the statements in
`src/shuttle/graph/weave.py`, copied here without change. Values are parameters: `$id` is a
stored query's id (`shuttle templates list` prints them), `$answer_id` an answer's id and
`$graph` the graph name. Open the store with any Relate client, as above.

Three relationships and three properties were added for them, and nothing existing changed:
`(:Template)-[:FILTERS]->(:SchemaElement)` (a stored query compares this field with fixed
values), `(:Template)-[:CORRECTS]->(:Template)` (a stored query that replaces another),
`SchemaElement.value_set` (the distinct values of a low-cardinality text field),
`SchemaElement.value_set_at` and `Template.filters_at`.

## 6. The weave: every question, the stored query that answered it, and the fields it reads

```cypher
MATCH (q:Question)-[:GOT]->(a:Answer)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (x)-[:INSTANCE_OF]->(served:Template)
OPTIONAL MATCH (kept:Template)-[:APPROVED_FROM]->(a)
OPTIONAL MATCH (a)-[:RECOMPILED_FROM]->(old:Answer)
RETURN a.id AS answer, q.id AS question_id, q.text AS question, a.at AS at, a.status AS status,
       a.path AS path, a.detail AS detail, x.params AS params,
       coalesce(served.id, kept.id) AS query, kept.id IS NOT NULL AS kept_here,
       old.id AS recomputed_from,
       COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS agents,
       COLLECT { MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan) RETURN DISTINCT p.id }
         AS plans
ORDER BY a.at, a.id
```

One row per answer: the question, who asked, when, the stored query it came from (served,
or kept from this answer when it was the first run) and the answer it was recomputed from,
if any. A refusal has no stored query. The explorer's graph view draws these rows as the
threads on its left side.

Two more statements give its other columns. `weave.QUERIES` lists every stored query with the
fields it reads (`USES`), the fields it compares with fixed values (`FILTERS`), what it corrects
or was corrected by (`CORRECTS`) and how many answers it served. `weave.FIELDS` lists the fields
at least one stored query reads, with how many do.

Result on the recorded memory: 327 rows, one per recorded answer; 95 of them were served from a stored query, and three agents appear (finance-bot, ops-bot, support-bot).

## 7. Recall: every answer that rested on one stored query

```cypher
MATCH (t:Template {id: $id})
CALL (t) {
  MATCH (t)<-[:INSTANCE_OF]-(x:Query)<-[:FROM_QUERY]-(a:Answer)
  RETURN a, x, 'served' AS how
  UNION
  MATCH (t)-[:APPROVED_FROM]->(a:Answer)-[:FROM_QUERY]->(x:Query)
  RETURN a, x, 'kept from' AS how
}
MATCH (a)<-[:GOT]-(q:Question)
RETURN a.id AS answer, how, q.text AS question, x.params AS params, a.at AS at,
       a.status AS status, a.row_count AS row_count, a.trust AS trust,
       COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS agents,
       COLLECT { MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan)-[:PLANS]->(pq:Question)
                 RETURN DISTINCT {plan: p.id, question: pq.text} } AS plans,
       COLLECT { MATCH (n:Answer)-[:RECOMPILED_FROM]->(a) RETURN n.id ORDER BY n.at }
         AS recomputed_as
ORDER BY a.at, a.id
```

Given a stored query's id, this returns every answer that came from it, either served from it
or the answer it was first kept from, with the question, the values the answer was asked with,
the agents that got it, the multi-step questions that used it and any answer recomputed from it
since. It is one statement. `shuttle recall TEMPLATE_ID` prints it with the blind-spot notes and
second opinions added.

Result on the recorded memory, with `$id` the stored query for "What is the ARR per product for monthly-billed Enterprise subscriptions?" (`5187b393…`): 5 rows, the answer it was kept from and 4 served later, given to finance-bot and support-bot.

## 8. Second opinion: other stored queries that read the same field differently

```cypher
MATCH p = (t:Template {id: $id})-[:FILTERS]->(e:SchemaElement)<-[:USES]-(o:Template)
WHERE o <> t AND o.graph = t.graph
OPTIONAL MATCH (o)-[g:FILTERS]->(e)
RETURN e.key AS key, e.name AS field, o.id AS id, o.canonical AS question,
       o.proposed_by AS written_by, o.parameters AS parameters,
       g IS NOT NULL AS filtered, g.constants AS constants, g.params AS params,
       g.negated AS negated, length(p) AS hops,
       [n IN nodes(p) | {label: labels(n)[0], id: coalesce(n.id, n.key),
                         name: coalesce(n.canonical, n.name)}] AS path,
       [r IN relationships(p) | type(r)] AS types,
       COUNT { (o)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS served,
       COUNT { (t)-[:USES]->(:SchemaElement)<-[:USES]-(o) } AS shared,
       COUNT { (t)-[:USES]->(:SchemaElement) } AS mine,
       COUNT { (o)-[:USES]->(:SchemaElement) } AS theirs,
       EXISTS { (o)<-[:CORRECTS]-(:Template) } AS corrected
ORDER BY field, filtered, shared DESC, id
```

For a stored query that compares a field with fixed values, this finds other stored queries
that read that field (two hops through the field: stored query, field, stored query), whether
they compare it with fixed values too and which, and how many fields the two read in common.
`shuttle recall` keeps those that read at least half of what the first one reads and that read
the field differently: with no fixed values, or with values the first one leaves out.

Result on the recorded memory, same `$id`: 6 rows (other stored queries that read `Subscription.plan_tier` or `Subscription.billing_cycle`). None is kept as a second opinion: every value this stored query compares with was named by its question.

## 9. Second opinion: the same word on another field

```cypher
MATCH (t:Template {id: $id})-[f:FILTERS]->(a:SchemaElement)
MATCH (o:Template)-[:FILTERS]->(b:SchemaElement)
WHERE o <> t AND o.graph = t.graph AND b <> a AND b.value_set IS NOT NULL
  AND NOT EXISTS { (t)-[:USES]->(b) }
MATCH p = (t)-[:USES]->(:SchemaElement)<-[:USES]-(o)
RETURN a.name AS field, f.constants AS my_constants, f.params AS my_params,
       f.negated AS my_negated, b.key AS key, b.name AS other_field, b.value_set AS present,
       o.id AS id, o.canonical AS question, o.proposed_by AS written_by, length(p) AS hops,
       [n IN nodes(p) | {label: labels(n)[0], id: coalesce(n.id, n.key),
                         name: coalesce(n.canonical, n.name)}] AS path,
       [r IN relationships(p) | type(r)] AS types,
       COUNT { (o)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS served,
       COUNT { (t)-[:USES]->(:SchemaElement)<-[:USES]-(o) } AS shared,
       COUNT { (t)-[:USES]->(:SchemaElement) } AS mine,
       EXISTS { (o)<-[:CORRECTS]-(:Template) } AS corrected
ORDER BY field, other_field, shared DESC, id
```

For a field the stored query compares with fixed values, this finds other stored queries that
compare a different field, one the first does not read, and takes the two-hop paths between the
two stored queries, through what both read. `shuttle recall` keeps the ones where a value the first compares with is
also a value of that other field. Its note then says the word may belong on the other field.

Result on the recorded memory, same `$id`: 116 rows. After the check on values, 4 stored queries remain; each reads "Enterprise" as `Customer.segment`, where this one reads "enterprise" as `Subscription.plan_tier`. The nearest was first written for "What is the ARR per product for monthly-billed Mid-Market subscriptions?"; its segment is a value filled in per question, so run for this question it reads Enterprise. Of the equally short paths to it, `shuttle recall` shows the one through `Subscription.billing_cycle`, a field of the same record as the contested one.

## 10. Since corrected: the mark on one answer

```cypher
MATCH (a:Answer {id: $answer_id})
CALL (a) {
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(old:Template)
  RETURN old
  UNION
  MATCH (a)<-[:APPROVED_FROM]-(old:Template)
  RETURN old
}
MATCH (old)<-[c:CORRECTS]-(new:Template)
RETURN old.id AS old, new.id AS new, new.canonical AS question, c.by AS by, c.at AS at,
       COLLECT { MATCH (n:Answer)-[:RECOMPILED_FROM]->(a) RETURN n.id ORDER BY n.at }
         AS recomputed_as
ORDER BY c.at
```

Given an answer's id, this follows the graph to the stored query it rested on and from there
along `CORRECTS` to the one that replaced it. A row means the answer was "answered from a
since-corrected query"; no property is set on the answer, the mark is the path. It also lists the
answers recomputed from this one.

Result on the recorded memory: no rows, because nothing in it has been corrected. After `uv run shuttle recall 5187b393 --correct-with 42b42626 --by data-lead --store data/company.rl --ledger data/memory.rl --recompute` (on a copy), each of the 5 answers returns one row with its recomputed answer.

## 11. The frontier: what no stored query reads, and what was refused

```cypher
MATCH (e:SchemaElement {graph: $graph})
WHERE coalesce(e.present, true) AND NOT EXISTS { (e)<-[:USES]-(:Template) }
OPTIONAL MATCH (e)-[:PROPERTY_OF]->(o:SchemaElement)
RETURN e.key AS key, e.name AS name, e.kind AS kind, o.name AS owner
ORDER BY coalesce(o.name, e.name), e.kind, e.name
```

```cypher
MATCH (q:Question)-[:GOT]->(a:Answer {status: 'refused'})
WHERE NOT EXISTS { MATCH (q)-[:GOT]->(b:Answer) WHERE b.status <> 'refused' }
RETURN q.text AS question, count(a) AS times, min(a.at) AS first_at, max(a.at) AS last_at,
       collect(DISTINCT a.refusal_reason) AS reasons, collect(a.detail)[0] AS detail,
       COLLECT { MATCH (q)-[:GOT]->(:Answer)-[:ASKED_BY]->(g:Agent)
                 RETURN DISTINCT g.name ORDER BY g.name } AS agents
ORDER BY times DESC, first_at
```

`UNREAD` lists the fields, labels and relationship types of one graph that are still in the
data and that no stored query reads. `REFUSED` lists the questions that only ever got a refusal,
how many times, when, why and who asked. Together they are the "Not known yet" page.

Result on the recorded memory: 63 parts of the data model are read by no stored query; 10 different questions were refused, 15 times in all.

## The memory with findings and the statements 12 to 14

A finding is an agent's conclusion stored with the answers it rests on and the ordered steps
that led to it (its flow). `docs/findings.md` describes the nodes and the tools. When
`data/demo/findings.json` is present, `uv run shuttle demo setup` also writes
`data/memory-findings.rl`: a copy of the recorded memory with three findings that a
`claude-haiku-5-5` agent wrote in a benchmark run, replayed with no model call. The recorded
memory itself (`data/memory.rl`) holds no finding. The statements below were run against that
copy.

## 12. A flow, step by step, dead ends included

```cypher
MATCH (f:Finding)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(s:Step)
OPTIONAL MATCH (s)-[:READS]->(e:SchemaElement)
RETURN f.title AS finding, s.ord AS step, s.role AS role, s.status AS status,
       s.row_count AS row_count, count(e) AS reads
ORDER BY finding, step
```

One row per step of each finding's flow: whether the finding cites it (`support`), whether it
was run and not cited (`explored`), or returned nothing or failed (`dead_end`), and how many
parts of the data model its query reads.

Result on the memory with findings: 14 steps over three flows. "Active customers at churn
risk" has three: ticket statuses (4 rows, support), tickets with an escalated tag (0 rows, dead
end), the customers (3 rows, support). "Deployment-caused incidents" has six, one of them
explored and not cited (50 rows).

## 13. Findings that rest on a field, and findings whose flows read the same fields

```cypher
MATCH (e:SchemaElement {graph: 'company', name: 'Ticket.status'})
MATCH (e)<-[:TOUCHES]-(:Query)<-[:FROM_QUERY]-(a:Answer)<-[:RESTS_ON]-(f:Finding)
RETURN f.title AS finding, count(DISTINCT a) AS answers
```

Result: one row, "Active customers at churn risk: overdue invoice plus open/pending ticket",
2 answers. This is the path `shuttle impact Ticket.status` follows to list findings.

```cypher
MATCH (f:Finding)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(:Step)-[:READS]->(e:SchemaElement)
      <-[:READS]-(:Step)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(o:Finding)
WHERE f.id < o.id
RETURN f.title AS a, o.title AS b, count(DISTINCT e) AS shared_fields
ORDER BY shared_fields DESC
```

Result: two rows. The deployment-caused incidents finding and the October ticket spike finding
share 13 parts of the data model; the churn risk finding and the ticket spike finding share 1.
No text is compared here: two investigations are alike when their steps read the same things.

## 14. What an investigation ruled out

```cypher
MATCH (f:Finding)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(s:Step {role: 'dead_end'})
RETURN f.title AS finding, s.ruled_out AS ruled_out
```

Result: one row, under the churn risk finding: "Count tickets with an escalated tag by status"
followed by the query that returned nothing. `Step.ruled_out` has its own full-text index, which
`shuttle find --ruled-out "escalated tickets"` searches, so a later agent can see that this was
tried and came back empty before trying it again.
