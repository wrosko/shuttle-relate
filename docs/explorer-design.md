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

Steps that the store cannot show are left out. The last step leads to "Try it":
with model keys, a live ask box that runs the real pipeline on one worker thread, shows the
steps as they happen, the rows, the query, this ask's time and cost against the first, and
refuses further asks at a spend cap. Without keys the box is off and names the variables.
Three reference views sit behind the story: every question, what breaks if, what is kept.

Plain words on screen (stored query, memory, reason to trust, model judgment, field); the
"Show Relate labels" switch (under "More") shows node labels and relationship types instead. The Cypher behind
each picture is one click away. The first ask is stated as slower and dearer than an agent
writing its own query; no number appears that the loaded store does not hold.

## The graph: step 5 of the `--demo` story

`shuttle ui --demo` opens on a recorded memory: three named agents that asked a stream of
questions about the demo company, with the stored queries they worked out or taught. The
weave (the nav calls it "The graph", route `#/weave`) is the whole memory in one picture:
what one agent works out, every agent reuses, and when a stored query turns out to be wrong,
the answers that used it can be listed and recomputed. It is step 5 of the story, shown after
the reader knows what a stored query is, with the story's stored query already lit.

Three columns: questions grouped by agent, the stored queries, and the fields they read. The
lines between them are the real relationships (an answer from a stored query, a stored query
that `USES` a field), not a layout. A node is taller the more it is reused. The Cypher behind
the left side is one click away, and the data of the three columns is read by
`weave.THREADS`, `weave.QUERIES` and `weave.FIELDS` through `/api/weave`.

**Calm by default.** The page shows structure first and detail on demand. The picture draws only the agent names with their question counts, the column heads and the
kind of record a group of fields belongs to. Hovering, focusing or clicking a node lights every path through it and dims the
rest; the fields on lit paths get their names, and a tip names the node under the pointer. A
side panel says in words what the node is, with links to the recall page and to "what breaks
if" for a field. Click keeps a node lit; Escape lets go.

**Grouping when dense.** With more than 60 answers, the questions of one agent that went to
one stored query are one node, as tall as the number of questions, so the left column stays
readable. A button switches to one node per question. With fewer, every question is a node.

**Marks and legend.** A legend sits above the picture. At rest it shows two marks (a stored
query, and the outline for one with a note); "All marks" opens the others. The marks, all
drawn from the memory: a stored query that has a note (an outline), one that has been corrected and is no
longer served (hollow, in the stop colour), one that corrects another (a ring), one that is
kept but not served because trust is low (grey), and a question that nothing stored answered
(an empty bar). A thread that carries answers with a note is drawn in the ink colour when
lit.

**Replay.** A slider shows how the memory filled up, answer by answer, and a button plays it.
Under reduced motion the button jumps to the end. The slider, the button and "Show every
question" sit behind one "More controls" disclosure. The side panel for a stored query says
who wrote it, how many answers used it, its note and one link; the questions it was asked as
and the fields it reads are folded to counts. Trust levels are left to the recall page,
where the evidence behind them is listed.

**Keyboard.** The picture is one tab stop. Inside it the arrow keys move: up and down within a
column, right and left across to the nearest connected node; Enter or space keeps a node lit,
Escape lets go. The picture has a label, every node has its own, and the side panel announces
what is selected. The story's left and right arrow keys do not act while the focus is in the
picture.

**Light and dark.** The picture and the pages below use the same colour variables as the rest
of the page and follow the system setting, or the theme button (auto, light, dark). Nothing is
drawn in a fixed colour. As elsewhere, the page loads no external script, font or image.

### The recall page and "Not known yet"

Opening a stored query (from the side panel, or `#/query/<template id>`) shows its recall
page: who wrote it, how many answers rested on it and who got them, the blind-spot notes (the
values it reads and the ones it leaves out), a table of every answer with its question linked,
and, when there is one, the nearest second opinion drawn as the path through the memory graph
(stored query, field, other stored query). A corrected query says by whom and what replaced it,
and each answer says whether it was recomputed. The Cypher behind the list and the path is one
click away (`weave.RECALL`, `weave.SECOND_OPINION`, through `/api/recall`).

"Not known yet" (`#/frontier`, `/api/frontier`) lists what the memory does not hold: the fields
no stored query reads, grouped by the kind of record they belong to, and the questions that were
asked and refused rather than guessed, with how often and by whom (`weave.UNREAD`,
`weave.REFUSED`).

### The landing step, the six-step story, and "More"

The top bar has four items: Story, The graph, Try it, More. With the recorded memory the page
opens (`#/`) on one sentence, a five-box sketch drawn from the store (the agents, the memory
with its count of stored queries, the data) and one button. The story then has six steps
(`#/step/1` to `#/step/6`), each from the loaded stores and nothing hard-coded: reuse (one
agent gets an answer from a query another agent worked out); a note (the word a stored query
reads one way, and the two fields it is a value of); the other reading (the nearest one, a
few hops away); one correction (on a copy of the memory, reaching every answer that used the
query, recomputed with no model call, with what each reading returns when run once on the
data); the whole memory (the graph above); a field is renamed (what reads it, on another
copy). Each step shows a headline, one sentence, one picture, one number and one button;
everything else is under one "Show more". A step is left out when the memory cannot show it.
The story's older addresses `#/tour/1` to `#/tour/6` open the step they named.
`shuttle demo run` prints the same numbers before its ten replay steps.

"More" (`#/more`) lists the reference pages (every question, what breaks if, not known yet,
findings, what is kept), the older ten-step replay as "The pipeline, step by step", and the two
switches. Without keys, "Try it" leads with recorded questions and names the keys in one line.

### Findings

"More" also lists Findings (`#/findings`). It is a reference page, like "Not known yet", not a
fifth item in the top bar: a finding is something an agent stored on purpose, and a reader
who has not met the story yet has no use for it. With no findings it says in one sentence that
none are stored and that an agent stores one with `note`, which is on in teach mode.

The page is a list and a detail, as "Every question" is. Each row has the title, the first
words of the conclusion, who wrote it and when, its kind, how many answers it rests on and,
for the first few current findings, whether it is still supported. The detail has the
conclusion as the agent wrote it, one line on freshness, the answers it rests on (each linked to
its question page and stored query), the fields it is about, and its steps in order: purpose
and outcome (`5 rows`, `empty`, `error`), with a dead end or a run the finding does not cite
marked in plain words and the query of a step behind "Show more". A flow that was run again is
listed with who ran it, when and what was changed, and opens in the same place. A replaced
finding says so and links to the newer one; one that rests on something that changed
(a stored query that was corrected, a field that left the schema) says so in one line.

Freshness runs the queries under a finding again, so it is never part of drawing the page: the
list and the detail come first, and `/api/finding_freshness` answers one finding at a time
(the first `check_findings` rows are asked for, the rest when opened). It reads `still
supported`, `rows changed` or `could not be checked` with the reason, and the page says what
it does not mean: that the conclusion is right. The data graph is opened read-only for the
length of the request and closed; a live session that already holds that file lends its own
connection, because a `.rl` file admits one. A store with no data graph reads `could not be
checked`.

"Show on the graph" opens the graph (`#/weave?finding=ID`) with the nodes on the finding's
paths lit: the asks whose answers it rests on, their agents and stored queries, and the fields
those paths reach (`highlight` in `/api/finding`, from `findings.why`). The graph payload has
no Finding node and the drawing does not change when no finding is given, so the finding is
named in the side panel and the lit nodes are the ones it rests on. Answers an agent wrote the
query for itself have no stored query, so their ask is lit with no line to a field; a field is
lit when a path of the finding reaches it. Pointing at anything lights that node's own paths
instead, and Escape returns to the finding's.

The page reads the first store that holds a finding. In `shuttle ui --demo` that is one more
store, "Recorded memory with findings": when `data/demo/findings.json` exists, a copy of the
recorded memory (as loaded, before the tour's correction) gets the layer replayed onto it with
no model call (`shuttle.demo.findings_layer`) and is added after the others. The stores the
story reads never hold a finding, so no number in the story depends on the layer. With no
layer file nothing changes, and a layer that does not replay is reported on the terminal and
left out.

## Principles taken from the design reference

The owner pointed to the front-end design guidance in `google-gemini/demolab` as the bar.
What this page takes from it, in our own words and inside our constraints:

1. Open directly on the content. No landing banner: the first screen is a story step with one
   sentence, a five-box picture drawn from the store and one button.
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

The weave is tuned for tens of stored queries and a few hundred questions. Beyond that the
columns get very thin and the question column is grouped by agent and stored query; a memory
of thousands of stored queries would need a different view. Names are not drawn on the picture
by default, only on hover, focus and selection, so a printout of it shows structure but few
labels. The replay slider is by answer count, not by time. In a narrow window (under 900
pixels) the detail panel stacks under the picture and the picture can scroll sideways.
Blind-spot notes cover text fields with at most 12 distinct values and the comparison forms
the reader recognises (`=`, `IN`, `<>`, property maps); they say what a stored query leaves
out, not that it is wrong. A second opinion is a lead, not a verdict. The tour's correction and
rename happen on copies, so the recorded memory itself stays as shipped. Multi-store questions
are not drawn. The live box calls `ask` and `resolve` only. Field notes
are shown only where the store holds one. The recorded two-readings question differs in what
is returned more than in meaning.
