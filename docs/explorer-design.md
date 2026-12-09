# Explorer design

What the `shuttle ui` page is for, what was wrong with the first version, and the rules the
current one follows. The page is `src/shuttle/explorer/index.html`: one static file, no build
step, nothing fetched from outside.

## Who looks at it, and what they should take away

The primary viewer is a hackathon judge with two minutes and no knowledge of shuttle. The
sentence they should be able to repeat after thirty seconds:

> shuttle is the shared memory of how a company's agents query its data: what one agent
> works out, every agent can reuse, and every answer comes with the path to why.

Three things they must see: a question worked out once and then answered from memory, with
real time and cost; the path from an answer to what it rests on; what depends on a field
before it changes.

## What was wrong with the first page

It opened on a force-directed drawing of about 110 nodes, two thirds of them schema, with
filters and legends before any content, and it used shuttle's internal nouns (template,
registry, ledger, evidence). Nothing said what had happened or why it mattered. The second
attempt fixed the structure but looked like a generated dashboard: coloured pills, a chip per
field, three accent colours, uppercase micro-labels, boxed statistics, cards on a tinted panel.

## Shape

A guided story is the default view, one idea per screen, each with one picture of at most a
dozen boxes drawn from the loaded memory store (nothing about the demo is hard-coded):

1. A new question: one agent asks; two models each write a query, they agree, the query is kept.
2. Another agent asks: a similar question is answered from memory; time and cost beside the first.
3. Why this answer: the path from answer to judgments, query, reason to trust and fields.
4. What breaks if: everything that depends on one field.
5. Then it changes: the field is renamed and the stale stored query is stopped.
6. No guessing: a question with two readings goes back to the agent; its choice is kept as a
   definition with who made it.
7. An agent teaches: a miss handed back, the agent's own query checked once, kept and reused.

The order follows the pitch: worked out once, reused by every agent, with the path to why.
Who asked is shown wherever the store has it. A first ask's one-off prompt-cache write is
shown apart from its cost and left out of the first-against-again comparison, which is
worded for the one pair on screen.

Steps that the store cannot show are left out. The last step leads to "Ask it yourself":
with model keys, a live ask box that runs the real pipeline on one worker thread, shows the
steps as they happen, the rows, the query, this ask's time and cost against the first, and
refuses further asks at a spend cap. Without keys the box is off and names the variables.
Three reference views sit behind the story: every question, what breaks if, what is kept.

Plain words on screen (stored query, memory, reason to trust, model judgment, field); the
"Relate names" switch shows node labels and relationship types instead. The Cypher behind
each picture is one click away. The first ask is stated as slower and dearer than an agent
writing its own query; no number appears that the loaded store does not hold.

## Principles taken from the design reference

The owner pointed to the front-end design guidance in `google-gemini/demolab` as the bar.
What this page takes from it, in our own words and inside our constraints:

1. Open directly on the content. No landing banner: the first screen is the first story step.
2. One headline, one or two sentences, one primary action per screen. The headline carries
   the scale; everything else stays quiet.
3. Three text sizes below the headline (17, 15, 13), nothing smaller, sentence case
   throughout. Hierarchy comes from weight and colour, not from more sizes.
4. One accent colour, a deep green, used for memory and for the primary action. Red only
   where something was stopped or refused. No tinted panels, gradients or shadows.
5. No decorative pills, chips, badges or kickers. Status is plain text; outlined shapes are
   for things that are part of the picture or can be pressed.
6. Group with whitespace and hairlines, never a box inside a box. Diagram boxes sit directly
   on the page.
7. Monospace only for real code: field names and Cypher. Numbers use tabular figures.
8. Motion is brief (about 0.2 s), only shows something arriving, and is off under
   reduced-motion. The page reads correctly with no animation at all.

A system font stack stands in for a loaded typeface, because the page must work offline.

## What was cut

The force-directed graph, the node inspector, search, filters and legends, the per-node
property tables, the boxed statistics, and the endpoints behind them (`/api/graph`,
`/api/node`, `/api/search`).

## Known limits

Multi-store questions are not drawn. The live box calls `ask` and `resolve` only. Field notes
are shown only where the store holds one. The recorded two-readings question differs in what
is returned more than in meaning.
