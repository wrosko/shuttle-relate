# Five queries over the memory graph

shuttle keeps everything it decides in one Relate graph (the memory store): questions,
answers, the queries behind them, stored templates, every model judgment, the schema elements
a template uses, definitions and who set them. These five statements read that graph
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
