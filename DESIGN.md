---
version: alpha
name: shuttle live session
description: >-
  Design rules for the page served by `shuttle try --web` (src/shuttle/session/page.html): two
  graphs, the data and shuttle's memory, lit by what each step ran. Light is the default theme.
colors:
  primary: "#1C1E21"
  on-primary: "#FFFFFF"
  light:
    background: "#F7F7F4"
    surface: "#FFFFFF"
    sunken: "#F1F0EC"
    ink: "#1C1E21"
    ink-soft: "#5A6068"
    line: "#DEDCD5"
    line-strong: "#C4C1B8"
    link: "#2459B8"
    memory: "#176B3F"
    memory-tint: "#E2F2E8"
    worked: "#4640A8"
    worked-tint: "#ECEBFA"
    changed: "#85550A"
    changed-tint: "#FAEFD2"
    corrected: "#8A2C68"
    corrected-tint: "#F7E5F0"
    error: "#AE2A21"
    error-tint: "#FBE6E3"
    kind-question: "#2F6FB7"
    kind-query: "#2A8C96"
    kind-evidence: "#8E959C"
  dark:
    primary: "#E9E7E2"
    on-primary: "#15171A"
    background: "#15171A"
    surface: "#1E2125"
    sunken: "#272B30"
    ink: "#E9E7E2"
    ink-soft: "#A4A9B1"
    line: "#343840"
    line-strong: "#4A4F58"
    link: "#8AB4F8"
    memory: "#7FD1A6"
    memory-tint: "#1B3327"
    worked: "#B3AEF5"
    worked-tint: "#2A2850"
    changed: "#E5BE6C"
    changed-tint: "#3A2F14"
    corrected: "#E7A0CF"
    corrected-tint: "#3D2134"
    error: "#F2A09A"
    error-tint: "#44201D"
    kind-question: "#7FB2EA"
    kind-query: "#6CC5CD"
    kind-evidence: "#7C828A"
typography:
  title:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 20px
    fontWeight: 650
    lineHeight: 1.3
  question:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.35
  answer:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.45
  graph-label:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 12px
    fontWeight: 600
    lineHeight: 1.2
  body:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 12px
    fontWeight: 600
    lineHeight: 1.4
  figure:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 14px
    fontWeight: 600
    lineHeight: 1.4
    fontFeature: '"tnum"'
  code:
    fontFamily: ui-monospace, SFMono-Regular, Menlo, monospace
    fontSize: 12.5px
    fontWeight: 400
    lineHeight: 1.5
rounded:
  sm: 4px
  md: 8px
  lg: 12px
  full: 999px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  xxl: 32px
  page-min-width: 1180px
  graphs-min-height: 360px
motion:
  expand:
    duration: 120ms
    timingFunction: ease-out
  pulse:
    duration: 1200ms
    timingFunction: ease-in-out
  light-up:
    duration: 190ms
    timingFunction: linear
  read:
    duration: 900ms
    timingFunction: ease-out
  add-node:
    duration: 420ms
    timingFunction: cubic-bezier(.2, 1.4, .4, 1)
  add-edge:
    duration: 500ms
    timingFunction: ease-out
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: 8px
  button-primary-disabled:
    backgroundColor: "{colors.light.line-strong}"
    textColor: "{colors.light.surface}"
  button-secondary:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: 8px
  button-secondary-hover:
    backgroundColor: "{colors.light.sunken}"
  panel:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    rounded: "{rounded.lg}"
    padding: 12px
  step-group:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    rounded: "{rounded.md}"
    padding: 8px
  chip:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.full}"
    padding: 4px
  verdict-memory:
    backgroundColor: "{colors.light.memory-tint}"
    textColor: "{colors.light.memory}"
    typography: "{typography.figure}"
    rounded: "{rounded.full}"
    padding: 4px
  verdict-worked:
    backgroundColor: "{colors.light.worked-tint}"
    textColor: "{colors.light.worked}"
    typography: "{typography.figure}"
    rounded: "{rounded.full}"
    padding: 4px
  verdict-changed:
    backgroundColor: "{colors.light.changed-tint}"
    textColor: "{colors.light.changed}"
    typography: "{typography.figure}"
    rounded: "{rounded.full}"
    padding: 4px
  verdict-corrected:
    backgroundColor: "{colors.light.corrected-tint}"
    textColor: "{colors.light.corrected}"
    typography: "{typography.figure}"
    rounded: "{rounded.full}"
    padding: 4px
  verdict-error:
    backgroundColor: "{colors.light.error-tint}"
    textColor: "{colors.light.error}"
    typography: "{typography.figure}"
    rounded: "{rounded.full}"
    padding: 4px
  step-row:
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    padding: 4px
  code-block:
    backgroundColor: "{colors.light.sunken}"
    textColor: "{colors.light.ink}"
    typography: "{typography.code}"
    rounded: "{rounded.sm}"
    padding: 8px
  data-node:
    backgroundColor: "{colors.light.sunken}"
    textColor: "{colors.light.ink}"
    typography: "{typography.graph-label}"
    rounded: "{rounded.full}"
  memory-node:
    backgroundColor: "{colors.light.kind-question}"
    textColor: "{colors.light.ink}"
    typography: "{typography.graph-label}"
    rounded: "{rounded.full}"
  popover:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: 12px
  text-input:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: 8px
---

# shuttle live session

This file follows the [DESIGN.md format](https://github.com/google-labs-code/design.md). It
is the working design document for one page, `src/shuttle/session/page.html`, which is what
`uv run shuttle try --web` serves. Change the page and this file together. The token values
above are the same values as the CSS variables at the top of the page;
`tests/test_session.py` checks that every colour here appears there, that the page says the
fixed words, and that no sentence on the page is longer than eight words.

## Overview

The page shows a live session as two graphs side by side. On the left is the data the agents
query, drawn as its schema. On the right is shuttle's memory, drawn node by node as it grows.
A real agent answers a question; the labels and relationships its statements name light up
on the left in the order they ran, and the nodes the memory read and wrote appear on the
right. The reader is an engineer who has never seen shuttle and will not read paragraphs.
They should be able to tell from the motion alone:

1. whether the answer was worked out on the data or came from memory,
2. what the memory gained or changed because of it,
3. what to click next.

The page shows; it does not explain. There are no paragraphs on it. Text is labels, numbers,
chips, legends and the agent's own answer. Everything else is one click away: a node's
detail in a popover, the Relate statements in a drawer.

Every highlight is drawn from something that ran. The server sends one `data` event per
statement on the data (its text, time, and the labels and relationships it names, found by
`shuttle.graph.touched`), and one `memory` event per step (the nodes and relationships
added, changed and read, found by reading the memory graph before and after). The page draws
those events and nothing else.

## Colors

Light is the default and is what the README screenshots show. Dark is the second theme,
chosen with the button in the header; the choice is remembered in the browser.

Neutral roles (`background`, `surface`, `sunken`, `ink`, `ink-soft`, `line`, `line-strong`)
carry the layout and both graphs at rest. `primary` is used for one thing: the button that
runs the next suggested step. `link` is for controls that open something.

Five colours carry meaning, and are used for nothing else:

| Role | Means | Where |
| --- | --- | --- |
| `worked` | the agent worked this out on the data now | verdict; the lit path on the data graph; relationships to nodes added in this step |
| `memory` | it came from memory: a stored query or a stored conclusion was used | verdict; the ring on the stored node that was used; the path to it; the stored query run again on the data graph |
| `corrected` | a person said a stored query was wrong and it was replaced | verdict; the ring and "Corrected" on the old stored query; the `CORRECTS` relationship |
| `changed` | the data is not what it was when something was stored | verdict; the written label on the data graph; "Changed" and "Replaced" on a stored conclusion; the `SUPERSEDES` relationship |
| `error` | something failed: a key, a provider, the store, a query | notices, a failed question |

Each has a tint for backgrounds. Colour is never the only signal: every coloured mark has
its word beside it ("From memory", "Corrected", "Changed") and a legend entry. Both graphs
list every meaning colour they can show.

Three `kind-*` colours, with `ink` and `worked`/`memory`, say what a memory node is. They are
a legend, not a meaning: `kind-question` for questions, `kind-query` for queries the agent
ran, `kind-evidence` for evidence. An answer is filled `worked` or `memory` by where it came
from. A stored query (square) and a stored conclusion (diamond) are `ink`: they are what the
memory keeps, and the darkest marks on the graph.

All text pairs meet 4.5:1 contrast in both themes. `ink-soft` is the lightest text allowed.

## Typography

One sans family (the system UI font) for everything a person reads. Monospace is for query
text, Relate statements, relationship names on the graphs, and nothing else.

- `title`: the page title, once.
- `question`: the current question, in the strip under the graphs.
- `answer`: the agent's answer, at most four lines; a click shows all of it.
- `body`: steps, chips, buttons, popovers.
- `label`: small headings and legends, in sentence case. No all-caps text.
- `graph-label`: names of labels on the data graph. Counts and memory-node captions are one
  step smaller (10.5px) and are the only text below 12px; they sit on a halo of the panel
  colour so a line never crosses them unreadably.
- `figure`: numbers that are compared (seconds, dollars, counts). Tabular digits.
- `code`: see above.

Numbers:

- Time is seconds with one decimal: `3.8 s`. A statement's time is milliseconds: `0.4 ms`.
- Cost is dollars with four decimals: `$0.0007`. One figure per question.
- Counts carry their unit: `26 rows`, `15 labels · 5,098 nodes`, `3 queries · 33 lookups`.
- No number is rounded up to look better.

## Layout

One screen, no page scroll at 1440 by 900. Four bands, top to bottom:

1. **Header.** Title, one line that names the two graphs ("Left: the company's data. Right:
   what shuttle remembers."), spend, theme button.
2. **Suggested steps.** Every step of the tour in one row of groups, one group per heading.
   Each group has its heading, one line saying what to watch, and its steps: a mark (done,
   next, later, running), who asks, and the question. Any step can be clicked.
3. **The graphs.** Two panels of equal width. Left: the data. Right: the memory. Each has a
   title with counts, and a legend. Under the data graph, one line with the statement that
   is lit and counts for the question. This band takes all the height that is left
   (`graphs-min-height` at least).
4. **The strip.** Three parts. The run button with the next step written on it, then who is
   asking, the question box and example questions as chips. The current question: step, who,
   question, verdict, seconds, cost, answer. Earlier questions, one line each, and the
   control that opens the Relate statements.

The page is `page-min-width` wide at least and must read well at 1280 and at 1440 by 900.

The data graph is laid out once, when the page loads, by a force layout written in the page:
40 deterministic starts, the one with the fewest crossing lines is kept. A label's circle
grows with the square root of its node count (10 to 25px radius). It does not move
afterwards.

The memory panel draws one question at a time: the trace of the current question, or of an
earlier one picked in the list. It is laid out in lanes in the order a question flows:
Question, Answer, Query, Stored. The lane header names the relationship between neighbouring
lanes. A new question clears the panel, so its size does not depend on how much the memory
holds. Agents are not nodes: the asker is a tag on the question, and a stored item says
"taught by X" and "reused by Y" under it. Evidence is not drawn.

This panel is an interim. Its look is to be replaced; what stays is the data under it. The
server sends, per tool call, a `doing` event when the call starts and a `stage` (the nodes it
used, added and changed, whole) when it ends, and keeps in the state the current `trace`
(stages in order, with the relationships among their nodes) and the `shelf` (every stored
query and conclusion with its state, who taught it and who reused it).

Density limits:

- The data graph shows labels and relationship types, never single records.
- A relationship's name is drawn only while it is lit; all names are in the node popovers.
- The memory panel draws five kinds of node, for one question. What the memory keeps is one
  count in the panel's header: stored queries and conclusions.
- A table in a popover shows at most 8 rows, then says how many there are.
- Value lookups (the memory reading the distinct values of a field) flash their label and
  leave no trail; they are counted apart from queries.

## Elevation & Depth

Flat. Panels are `surface` on `background` with a 1px `line` border and no shadow. The
popover and the drawer are the only things that sit above the page; each has a 1px
`line-strong` border and a soft shadow so it reads as temporary. On the graphs, depth is
order of drawing: relationships, then nodes, then labels on their halo.

## Shapes

`rounded.lg` for panels, `rounded.md` for buttons, inputs, step groups and popovers,
`rounded.sm` for code blocks, `rounded.full` for verdicts and chips. Borders are 1px.

Shape says what a memory node is, with colour as a second cue: agent, a named outline;
question, answer, query, evidence, circles of decreasing size; stored query, a square;
stored conclusion, a diamond. An answer that was not stored is a dashed outline. On the data
graph every label is a circle.

## Motion & Micro-interaction

Motion is the page's main statement, so each kind of motion means one thing and nothing
moves for decoration.

| Motion | Means | Driven by |
| --- | --- | --- |
| A label or relationship on the data graph lights, one after another, with a number (`light-up`) | a statement named it, in this order | a `data` event's `touched` list |
| Dashes run along a lit relationship | that statement is the one being shown | the same event |
| A lit path stays, thinner | it ran earlier in this question | earlier `data` events of the question |
| A dashed ring and "Changed" on a label | a statement wrote to it | a `data` event's `written` list |
| A wave from a memory node, twice (`read`) | the step read it | a `memory` event's `read` list |
| A ring that stays on a stored node | the answer rests on it | a `memory` event's `used` list |
| A dashed green line from the question to a stored conclusion | this question was answered from it; the memory stores no relationship for that, so the line is dashed and goes when the next question starts | the same list, for a `find` |
| A node grows in (`add-node`); a relationship draws itself (`add-edge`) | the step created it | a `memory` event's `add_nodes` and `add_edges` |
| A dot fades in and out (`pulse`) | the agent is working | the session being busy |
| The line under the question names what is being done | a tool call is running | a `doing` event, sent when the call starts |

Order within a step is the order of the story: what the memory read, then what ran on the
data, then what the memory gained. Events are sent as they happen (a `doing` when a tool call
starts, a `data` as each statement runs, a `step` and a `memory` when the call ends). They
can arrive milliseconds apart, so the page queues them and gives each a minimum time on
screen (about a quarter of a second for a `doing`, half a second for what was used and for
what was added, shorter when a backlog builds); nothing is shown that did not run. When a question starts, the last question's nodes and
paths fade to rest and its lit path on the data graph clears.

Events are played from a queue. With a backlog the pauses shorten; on a reload everything
already done is drawn at once, without motion. With "reduce motion" set, nothing animates
and every state is still shown.

A click on a node opens its popover. A click on an earlier question brings its nodes back
to full strength and fades the rest.

## Voice & Content Strategy

Plain words, engineer to engineer. No sentence on the page is longer than eight words. The
page labels what is there and says what happened; it does not argue, and it does not say
what something is not.

Fixed vocabulary:

| Say | For |
| --- | --- |
| "Worked out now" | the agent wrote and ran a query for this question |
| "From memory" | a stored query answered it |
| "From a stored conclusion" | a stored conclusion answered it |
| "Corrected" | a stored query was replaced after a person said it was wrong |
| "Changed" | the data no longer returns what a stored conclusion rests on; the data was written to |
| "Replaced" | a stored conclusion that a newer one supersedes |
| "No answer" | the question ended without one; the reason follows |
| "stored query", "stored conclusion" | the two things the memory keeps |
| "the memory" | shuttle's graph; not "the registry", "the ledger" or "the cache" |

Rules:

- Name the agent ("finance-agent"). Do not write "the user" or "the AI".
- Say what a control does: "Run step 3", "Ask", "Relate statements (142)".
- Guidance on what to ask stays on screen: every suggested step with its question and who
  asks, one line per group saying what to watch, and example questions beside the ask box.
- What to watch is one short positive line: "Other words. The stored query answers."
- Relationship names appear as they are in the graph (`FROM_QUERY`). No ids or hashes
  outside the drawer.
- No slogans, no exclamation marks, no praise of the product, no emoji. Do not say "cheaper"
  or "more accurate".
- An error is one sentence that says what is wrong and what to do. It is the one place a
  longer sentence is allowed, because it comes from the session, not the page.
- Text from the data, the memory or the agent is set as text, never as markup.

## Components

The component tokens in the front matter are written against the light theme
(`{colors.light.*}`). The dark theme uses the same role names under `colors.dark`. The
top-level `primary` and `on-primary` are the light values (the format requires `primary`).
Borders are given in prose here because the format's component properties do not include
one.

**Primary button** (`button-primary`). One: "Run step N" followed by who asks and the
question. Working or disabled: `button-primary-disabled`. When every step is done it reads
"All steps done. Ask your own."

**Secondary button** (`button-secondary`), **chip** (`chip`). "Ask", the theme button, and
example questions. A chip puts its question through as the chosen agent. 1px `line` border.
Hover: `sunken`. Disabled while a question runs.

**Step group** (`step-group`). Heading, watch line, step rows. The group that holds the next
step has a `line-strong` border. Step row marks: done, a filled `ink-soft` circle with a
tick; next, filled `primary` with the number; later, an outline; running, the pulse on a
`sunken` row. Text is cut to two lines; the full question is the tooltip.

**Panel** (`panel`). Title, counts in `ink-soft`, legend at the far side or the foot.

**Data graph** (`data-node`). At rest: `sunken` circles with `line-strong` outlines, name and
count under each, relationships as thin `line-strong` curves with an arrowhead. Lit: outline,
tint fill and path in the meaning colour of the tool that ran the statement (`worked` for a
query the agent wrote, `memory` for a stored one run again, `changed` for a write), with the
order as a small numbered badge and the relationship's name on the path. While anything is
lit the rest is dimmed. The line under the graph gives the statement's verdict-coloured
label, its text, its time, and the question's counts.

**Memory graph** (`memory-node`). Lanes and shapes as under Layout and Shapes. A question's
caption is its text, cut short; an answer's is its row count or "not stored"; a stored
query's and a stored conclusion's is its question or title above it. States: new this
question, full strength; earlier, faded; read, a wave; used, a ring in `memory`; corrected, a
ring in `corrected`, the caption in `ink-soft`, "Corrected" beside it; replaced or changed,
the same in `changed`. No caption is struck through: a relationship passing behind a caption
must never look like a state. Relationships at rest are thin curves; those created or followed in
the current question are drawn in the meaning colour. `ASKED_BY` is not drawn: the asker is the tag on the question.

**Popover** (`popover`). Opens on a click on any node, closes on a click elsewhere or
Escape. Data label: count, fields, relationships in and out with their counts. Stored query:
state, who wrote it, the fields it reads, its text in a `code-block`. Answer: where it came
from, columns, rows. Stored conclusion: title, text, who wrote it, how many answers it
rests on. Other kinds: their properties.

**Current question.** Step and who as outlined pills, the question in `question`, then
verdict pills (`verdict-*`, at most two), seconds and cost in `figure`, then the answer.
From memory, the time the question took when it was first worked out follows: `3.9 s · first
time 6.9 s`. A grey "Reminded once" follows the verdict when the session reminded the agent
to store what it found.
While it runs: the pulse dot and "Working" with the seconds.

**Earlier questions.** One line each: a dot in the verdict's colour, who, the question cut
short, the verdict in words, seconds, cost. The newest is last and stays in view.

**Statements drawer.** Opened by "Relate statements (n)". For the current question: the
statements run on the data (queries first, each with its time and parameters; value lookups
as one counted line), then per step the statements the memory graph ran. Query text is in
`code-block`, wrapped.

**Text input** (`text-input`). Focus: 2px `link` outline. Disabled while running.

**Notice.** `error` on `error-tint`, one sentence. A failed start shows only the title and the
notice.

**Theme button.** Top right, text only: "Dark" in the light theme, "Light" in the dark one.

## Do's and Don'ts

- Do drive every highlight from an event the server sent. Don't animate anything else.
- Do keep the order: memory read, data run, memory gained.
- Do keep a node where it was first placed. Don't re-run a layout when the graph grows.
- Do keep every suggested step, its question and who asks on screen.
- Do use a meaning colour only for its meaning. Don't colour for decoration or emphasis.
- Do put detail in a popover or the drawer. Don't put a paragraph on the page.
- Don't write a sentence over eight words, a "this is not X" phrase or a comma chain.
- Don't draw single records of the data. The left graph is the schema, with counts.
- Don't use monospace for prose.
- Don't add an image, a web font, a script or anything loaded from the network. The page is
  one file and works offline.
