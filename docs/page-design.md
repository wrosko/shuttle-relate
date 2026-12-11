---
version: alpha
name: shuttle live session
description: >-
  Design rules for the page served by `shuttle try --web` (src/shuttle/session/page.html). At
  any moment it shows three things: a graph on the left (the data or the memory, one at a
  time, with a switch), the current question with its answer, and one
  line about memory. Everything else is behind a click. Light is the default theme.
colors:
  primary: "#14161A"
  on-primary: "#F2F3EF"
  light:
    bg: "#F2F3EF"
    surface: "#FFFFFF"
    sunken: "#F6F6F2"
    node: "#FAFAF7"
    ink: "#14161A"
    ink-2: "#3E423D"
    soft: "#565B55"
    mute: "#636862"
    line: "#D5D8D0"
    line-strong: "#8E938B"
    mid: "#6F746D"
    edge: "#9A9F97"
    band: "#14161A"
    on-band: "#F2F3EF"
    band-soft: "#C9CCC4"
    band-line: "#3A3D40"
    band-sunken: "#2A2D30"
    worked: "#3B35B8"
    worked-tint: "#E4E3F8"
    memory: "#136B3C"
    memory-tint: "#DCEDE1"
    changed: "#7A4300"
    changed-mark: "#E0A008"
    changed-tint: "#FBEFD0"
    corrected: "#86266A"
    corrected-tint: "#F3DDEB"
    error: "#AE2A21"
    error-tint: "#FBE6E3"
  dark:
    bg: "#16181B"
    surface: "#1F2226"
    sunken: "#25282D"
    node: "#22252A"
    ink: "#ECEDE8"
    ink-2: "#C5C8C1"
    soft: "#A3A8A0"
    mute: "#8D928A"
    line: "#33373C"
    line-strong: "#5C6168"
    mid: "#7D8279"
    edge: "#5A5F66"
    band: "#0C0D0F"
    on-band: "#ECEDE8"
    band-soft: "#B4B8B0"
    band-line: "#34373B"
    band-sunken: "#1C1E22"
    worked: "#ABA6F4"
    worked-tint: "#2A2852"
    memory: "#7ACB9E"
    memory-tint: "#1A3226"
    changed: "#E6BC62"
    changed-mark: "#D69A10"
    changed-tint: "#3A2E12"
    corrected: "#E49BCB"
    corrected-tint: "#3C2033"
    error: "#F0A29B"
    error-tint: "#43201D"
typography:
  wordmark:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 22px
    fontWeight: 800
    lineHeight: 1
  question:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 26px
    fontWeight: 700
    lineHeight: 32px
  stored-question:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
  verdict:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 36px
    fontWeight: 800
    lineHeight: 44px
  seconds:
    fontFamily: IBM Plex Mono, ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace
    fontSize: 36px
    fontWeight: 500
    lineHeight: 44px
  row-name:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 18px
    fontWeight: 600
    lineHeight: 44px
  row-figure:
    fontFamily: IBM Plex Mono, ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace
    fontSize: 20px
    fontWeight: 500
    lineHeight: 44px
  body:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.4
  caps:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 12px
    fontWeight: 800
    lineHeight: 1.4
    letterSpacing: 0.08em
  graph-label:
    fontFamily: Archivo, "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif
    fontSize: 12px
    fontWeight: 700
    lineHeight: 1.2
  fact:
    fontFamily: IBM Plex Mono, ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace
    fontSize: 12px
    fontWeight: 400
    lineHeight: 18px
  code:
    fontFamily: IBM Plex Mono, ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace
    fontSize: 12.5px
    fontWeight: 400
    lineHeight: 18px
rounded:
  none: 0px
  full: 999px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  xxl: 32px
  band-height: 56px
  row-height: 44px
  record-height: 34px
  data-column: 47.2%
  page-min-width: 1100px
  page-min-height: 640px
motion:
  pulse:
    duration: 1100ms
    timingFunction: ease
  flow:
    duration: 600ms
    timingFunction: linear
  light-up:
    duration: 190ms
    timingFunction: linear
  tone:
    duration: 200ms
    timingFunction: ease
  dim:
    duration: 250ms
    timingFunction: ease
  land:
    duration: 520ms
    timingFunction: cubic-bezier(.2, 1.4, .4, 1)
  chevron:
    duration: 150ms
    timingFunction: ease
  appear:
    duration: 320ms
    timingFunction: ease
components:
  band:
    backgroundColor: "{colors.light.band}"
    textColor: "{colors.light.on-band}"
    typography: "{typography.body}"
    height: 56px
  button-run:
    backgroundColor: "{colors.light.on-band}"
    textColor: "{colors.light.band}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    height: 40px
  button-quiet:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.fact}"
    rounded: "{rounded.none}"
    height: 28px
  panel:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    rounded: "{rounded.none}"
    padding: 16px
  tag:
    backgroundColor: "{colors.light.ink}"
    textColor: "{colors.light.bg}"
    typography: "{typography.fact}"
    rounded: "{rounded.none}"
    padding: 8px
  rail-station:
    textColor: "{colors.light.soft}"
    typography: "{typography.caps}"
  verdict-worked:
    textColor: "{colors.light.worked}"
    typography: "{typography.verdict}"
  verdict-memory:
    textColor: "{colors.light.memory}"
    typography: "{typography.verdict}"
  verdict-changed:
    textColor: "{colors.light.changed}"
    typography: "{typography.verdict}"
  verdict-corrected:
    textColor: "{colors.light.corrected}"
    typography: "{typography.verdict}"
  verdict-error:
    textColor: "{colors.light.error}"
    typography: "{typography.verdict}"
  read-as:
    textColor: "{colors.light.corrected}"
    typography: "{typography.fact}"
  correction-now:
    backgroundColor: "{colors.light.corrected-tint}"
    textColor: "{colors.light.corrected}"
    typography: "{typography.fact}"
  correction-was:
    textColor: "{colors.light.soft}"
    typography: "{typography.fact}"
  memory-node:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.graph-label}"
    rounded: "{rounded.none}"
  memory-node-stored:
    backgroundColor: "{colors.light.memory-tint}"
    textColor: "{colors.light.memory}"
    rounded: "{rounded.none}"
  memory-node-corrected:
    backgroundColor: "{colors.light.corrected-tint}"
    textColor: "{colors.light.corrected}"
    rounded: "{rounded.none}"
  answer-box:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    rounded: "{rounded.none}"
    padding: 20px
  answer-row-changed:
    backgroundColor: "{colors.light.changed-tint}"
    textColor: "{colors.light.changed}"
  records:
    backgroundColor: "{colors.light.sunken}"
    textColor: "{colors.light.ink}"
    typography: "{typography.fact}"
  chip-stored:
    backgroundColor: "{colors.light.memory-tint}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    height: 32px
  chip-skipped:
    textColor: "{colors.light.mute}"
    typography: "{typography.fact}"
    rounded: "{rounded.none}"
    height: 26px
  memory-mark:
    backgroundColor: "{colors.light.mid}"
    rounded: "{rounded.none}"
    size: 14px
  drawer:
    backgroundColor: "{colors.light.band}"
    textColor: "{colors.light.on-band}"
    typography: "{typography.code}"
    padding: 12px
  popover:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    padding: 12px
  data-node:
    backgroundColor: "{colors.light.node}"
    textColor: "{colors.light.ink-2}"
    typography: "{typography.graph-label}"
    rounded: "{rounded.full}"
  text-input:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    height: 36px
  notice:
    backgroundColor: "{colors.light.error-tint}"
    textColor: "{colors.light.error}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
---

# shuttle live session

This file follows the [DESIGN.md format](https://github.com/google-labs-code/design.md). It
is the working design document for one page, `src/shuttle/session/page.html`, which is what
`uv run shuttle try --web` serves. Change the page and this file together. The colour tokens
above have the same names and values as the CSS variables in the page's `:root` (light) and
`:root[data-theme="dark"]` blocks. `tests/test_session.py` checks that every colour here is
in the page, that the page and this file both say the fixed verdict words, and that no
sentence on the page is longer than eight words.

## Overview

One rule: at any moment the screen shows three things.

1. **A graph** (left), with a two-way switch in its title, "Data | Memory". Data: the data
   at schema level, lit by what the current statement names, with a one-line key under it.
   Memory: the memory store as a node-link graph in the same style, with its own legend. The
   page shows the data while a query runs on the data and switches to Memory for "Why this
   answer", a correction, a hit and a newly stored query. A click on Data or Memory is a
   choice that holds until the next question starts.
2. **The current question with its answer** (right): who asks, the question, what is being
   done, the verdict, the seconds, the agent's written answer ("In words"), the rows.
3. **One line about memory** (bottom right): how many items are stored, how often they were
   reused, one mark per item, and a one-line key to the marks.

Everything else is behind a click: the suggested steps, the ask box, the query that ran and
the statement Relate ran on the memory, the records behind a row, the items a cell holds, a
record's fields, the memory shelf, the rest of the agent's text, the box for a correction.

The reader is an engineer who has never seen shuttle and will not read paragraphs. From the
screen alone they should be able to tell:

1. whether the answer was worked out on the data now or came from memory,
2. what memory saved when it came from memory,
3. that the rows are real records, and what happens when one of them changes.

Word budget: about 50 visible words outside answer rows and graph labels. No sentence over
about seven words (the test allows eight). No paragraphs. Text on the page is labels, counts,
the question, the verdict word, the rows and three lines of the agent's own answer under "In
words" (the rest on "more"; the header folds the section away).

Nothing is shown that did not run. The server sends events as things happen, and the page
draws those events and nothing else:

| Event | Sent when | Carries |
| --- | --- | --- |
| `question` | a question starts | who asks, the text |
| `doing` | a tool call starts | the tool, and its stage (`memory`, `data` or `stored`) |
| `data` | a statement finishes on the data | its kind (`query`, `lookup`, `write`), the tool that ran it, the labels and relationship types it names in order, the labels it wrote |
| `step` | a tool call ends | what it did, the query and its parameters, the query's equality filters (`filters`, as "field = value"), the first 8 rows, the row count, the answer id, the terminal command for the query, what Relate ran on the memory for it (`relate`: a note, the statement count, the milliseconds, the statement), for an ask `match` (the stages of how it matched, below) and `readings` (`reading_for`, `reading_label`, `readings`, `other_readings`, `reading_note`, `said`), and for a correction `correction` (below) |
| `memory` | a tool call ends | the `stage` (what it used, added and changed in the memory graph, hit or miss), the `shelf` (every stored item with its state, who taught it, who reused it) and `trace_edges` (the relationships between the memory nodes it touched) |
| `why` | "Why this answer" ends | the `path` (question, rows, the stored query and who wrote it, judgments, evidence, fields read, the query), `relate` and `match`: the stages `{key, label, fact, statement?, ...}` (`session/matchview.py`); a stage that was not recorded is not in the list |
| `closing` | the question ends | the verdict source, seconds, cost, `figures`, `match`, `rows_changed`, `readings` |
| `change` | a record or the data was changed | what changed, whether it was applied |

## Colors

Light is the default and is what the README screenshots show. Dark is the second theme,
chosen with "Dark" at the foot of the steps panel (or `?theme=dark`); the choice is
remembered in the browser. The page never follows the system setting.

Neutral roles carry the layout and the data graph at rest: `bg`, `surface`, `sunken`,
`node` (a data circle at rest), `ink`, `ink-2`, `soft`, `mute`, `line`, `line-strong`, `mid`
(lookups, verified marks), `edge` (arrows at rest). The `band` roles (`band`, `on-band`,
`band-soft`, `band-line`, `band-sunken`) colour the black band on top and the query drawer.
`primary` and `on-primary` in the front matter are `ink` and `bg`, because the format needs
a `primary`.

Four colours carry meaning, and are used for nothing else. Each has a tint for backgrounds:

| Role | Means | Where |
| --- | --- | --- |
| `worked` | worked out on the data now | verdict "Worked out now"; the lit path of a query the agent wrote; the rail; a mark as it lands |
| `memory` | came from memory | verdicts "From memory" and "From a stored conclusion"; the lit path of a stored query run again; the match rule and the "stored query" chip; the mark in use; the stored query's node on the "why" path |
| `corrected` | a person said a stored query was wrong and it was replaced | verdict "Corrected"; the path of a correction; a corrected mark; the "Corrected" state on the shelf; "Corrected by" on a hit; the "now" line and the new figures of the correction block; the new stored query, the hollow old one and the `CORRECTS` line in the memory graph; the "read as" line under a verdict (the reading a correction acts on) |
| `changed` | the data was written to, or an answer differs from last time | verdicts "Changed" and "Conclusion out of date"; a written label; changed rows; the footer note after an edit; a changed mark; the memory's line on what differed; "unverified, not served" after a correction |

`changed-mark` is the brighter amber for marks, rings and lines; `changed` is the darker one
for text. `error` and `error-tint` are for "No answer" and the notice that a start failed.

Colour is never the only signal. Every verdict has its word, a hit has "same as", a skipped
step is struck through, a changed row shows the old figure struck beside the new one, a
correction says "read as" and "now" and strikes the old figure, and a stored conclusion's mark
is a diamond.

## Typography

The mocks use Archivo for text and IBM Plex Mono for figures and code. The page fetches
nothing from the network and bundles no font, so it names them first in the stack and falls
back to what the machine has: `--sans` is Archivo, then Helvetica Neue, Helvetica, Arial,
system-ui; `--mono` is IBM Plex Mono, then ui-monospace, SF Mono, Menlo, Consolas. On a
machine without them, the page is set in a system grotesque and a system monospace.

- `question`: the current question, 26px bold, at most three lines.
- `verdict` and `seconds`: the verdict word at 36px, the seconds beside it in mono at the
  same size. While a question runs, the verdict line says what is being done in `soft`, at
  20px semibold, with the seconds at 20px: small and grey, not in the verdict's size.
- `stored-question`: the stored question a hit was matched to.
- `row-name` and `row-figure`: an answer row's name and its measure (the last column that
  holds one). Column heads over the rows are 11px mono in `soft`.
- `caps`: section names ("Memory", the data's title, the rail's stations, group names in the
  steps panel, the "In words" header at 11px, a nested table's caption, "Memory (Relate)" in
  the drawer). The other upper-case text is mono and small: a stage's name in the stages
  block, the "read as" and "now" keys of a correction (11px).
- `graph-label`: label names on the data graph and the memory graph; counts under them are 11px mono. Both sit on
  a halo of the page colour so an arrow never crosses them unreadably.
- `fact`: mono 11 to 14px for counts, cost, provenance, record fields, the rail's facts, the
  "read as" line, the correction block, the steps an investigation kept, the memory's line on
  what differed.
- Captions under the question (a suggested step's `caption`, at most eight words; else the
  first sentence of its `look_for`) are 13px sans in `soft`, at most two lines.
- `code`: the query in the drawer.

Numbers:

- Time is seconds with one decimal: `5.2 s`.
- Cost is dollars with four decimals: `$0.0020`. One figure per question.
- Figures with decimals get thousands separators and two decimals: `10,698.80`. Years and
  ids stay as they are.
- Counts carry their unit: `26 rows`, `33 lookups`, `5,098 records`.
- No number is rounded to look better.

## Layout

One screen, no page scroll, at 1440 by 900 and at 1280 wide. Minimum 1100 by 640.

1. **The band** (56px, `band`). Left: "shuttle". Right: "Next" and the next suggested
   question; "Run"; "n of N", which opens the steps panel; "Ask your own", which opens the
   ask box.
2. **The graph** (left column, 47.2% wide). The title is the switch, "<data title> | Memory",
   in caps, with a count beside it: the data's record count, or in Memory "N stored queries ·
   N conclusions · N questions" ("queries" when the column is narrow). Then the graph and its
   one-line key (the data's, or the memory's legend).
3. **The question** (right column). The tag with who asks; the question (or, on a hit, the
   match); for a suggested step, a one-line caption; the rail (a miss), the skipped chips (a
   hit) or the correction block (a correction); the verdict line with the cost and "Query"
   at the far side; the memory's line on what differed (a stored conclusion out of date);
   "read as" (an answer from a query with equality filters); "In words"; the steps an
   investigation kept; the answer box. When the answer has no rows, its rows mostly hold
   lists, or it stored a conclusion, "In words" leads open and the rows are behind a "rows"
   link.
4. **The memory line** (right column, foot), with its key under it. Opens in place into the
   shelf.
5. **The query drawer** (right column, under the memory line, `band`), when opened.

The data graph is a free-form graph: one circle per label, radius 13 to 34px with the square
root of the count, and one arrow per relationship type (a loop for a type from a label to
itself). It is laid out in the page by a small force layout run from 40 fixed starts; the
start with the fewest crossing arrows is kept, so the same schema at the same size gives the
same picture. It is laid out again only when the window is resized or the schema changes
after a write. Relationship names are nudged off the circles and off each other.

The memory graph is drawn the same way (hairlines, names on a halo) but laid out by a force
layout that keeps positions between updates, starts warm from the last picture and glides for
a moment when new nodes arrive. Nodes: a stored query (square), a stored conclusion
(diamond), a question (small dot), an asker (dark tag) and a data field a stored query reads
(ring; a field two stored queries read is one node). Answers, evidence, decisions and steps
are not nodes: they fold into a count on the stored query ("N×" answers) and its popover.
More than 6 questions on one stored query fold into "+n questions".

The answer box shows as many rows as fit (at most 8, 44px each), then "+n more". Opened
records push the rows below them and the box scrolls inside itself.

Density limits:

- The data graph shows labels and relationship types, never single records. A relationship
  type's name is shown on hover and while it is lit.
- The memory graph shows a relationship's name only while it is lit. A line through a folded
  node is named with the run ("GOT › ASKED_BY"). A question's label shows when it is lit or
  hovered.
- The memory line shows the last 22 marks, then "+n".
- The shelf is one column and scrolls inside itself with a visible scrollbar (168px high at
  most).
- A nested table under a row shows its first items, then "+n more".
- A records popover shows 3 records. The records behind a row show 8 at most.

## Elevation & Depth

Flat. The answer box, panels and popovers have a 1.5px `ink` border. Three things sit above
the page and have a soft shadow so they read as temporary: the steps panel, the ask box and
the popover. The query drawer is part of the right column, not an overlay. On the data graph
depth is order of drawing: arrows, then circles, then names on their halo.

## Shapes

No rounded corners: buttons, inputs, chips, panels and the answer box are square
(`rounded.none`). Round things are round for a reason: a data label is a circle; a rail
station is a ring that fills when done; the working dot pulses.

Memory marks say what is stored by shape and its state by fill:

| Mark | Means |
| --- | --- |
| square | a stored query |
| diamond | a stored conclusion |
| grey, filled | verified, or current |
| hollow | unverified, or replaced |
| `corrected`, filled | corrected |
| `changed-mark`, filled | changed |
| `memory`, filled and ringed | in use for the question on screen |
| `worked`, filled, dropping in | stored by this question |
| dashed `worked` outline with a dot | being stored now |

Dashed lines mean "not done, or not there": skipped chips, the mark being stored, a disabled
edit button, the ring of a label a statement wrote to.

## Motion & Micro-interaction

Each motion means one thing, and nothing moves for decoration.

| Motion | Means | Driven by |
| --- | --- | --- |
| Labels and arrows light one after another in the meaning colour, numbered 1, 2, 3 (`light-up`, 190ms each) | a statement on the data named them, in this order | a `data` event's `touched` list; the colour from its tool (`run`, `remember`, `note`: worked; `ask`, `find`: memory; `recall`: corrected; a write: changed) |
| Dashes run along a lit arrow (`flow`) | this is the statement being shown | the same event |
| A lit path stays, thinner | it ran earlier in this question | earlier `data` events |
| The last question's path stays lit after the verdict | what that question touched | nothing clears it until the next question starts |
| The rest of the graph dims (`dim`) | something is lit | any lit statement |
| A label flashes grey for a moment, no number | a value lookup on one field | a `data` event of kind `lookup` |
| A dashed amber ring and "Changed" above a label | a statement wrote to it | a `data` event's `written` list |
| A rail station's ring turns active, then fills, with its fact | the memory was read; statements ran on the data; rows came back | `doing` (stage), `memory` (`stage`: hit or miss), `data`, `step` (rows) |
| The Memory station stays an open ring | a miss | a `memory` stage of `ask` or `find` with no hit |
| The verdict line says what is being done, the seconds tick, a dot pulses (`pulse`) | a tool call is running | a `doing` event; the clock runs from the start of the question |
| The verdict word replaces it, with the measured seconds | the question ended | `closing` |
| The match appears in place of the question | a hit | a `memory` stage with `hit` and a used stored item |
| A mark drops into the memory line (`land`) | this question stored an item | a `memory` stage's `added` list |
| A mark turns green and ringed | the answer rests on it | the stage's `used` list |
| Rows move to the top in amber, old figure struck | the same stored query gives other rows after a change | `closing`'s `rows_changed` |
| A chevron turns (`chevron`) | a row, or the shelf, is open | a click |
| The left panel switches to the memory graph | "Why this answer", a correction, a hit or a newly stored query | the `why` event, a `step` event's `correction`, a `memory` stage with a hit or `added` |
| The memory graph glides to new positions for a moment | new nodes arrived | `memory` events' `add_nodes` and `add_edges` |
| A stored query lights indigo, with the fields it reads | this question stored it | the stage's `added` list |
| Asker, question, stored query and fields light green (amber when the stored conclusion is stale), the relationship names show on the lit lines | a hit | the stage's `used` list and `trace_edges` |
| The new stored query lights plum, the old one hollow, `CORRECTS` lit, the re-run questions lit | a correction | a `step` event's `correction` |
| A replaced conclusion and `SUPERSEDES` light amber; `READS_AS` and `ALTERNATIVE_TO` light | a conclusion was refreshed; a scoped reading served a hit | the `memory` stage's relationships |
| The data graph comes back | a query runs on the data, or the person clicks Data | the next `data` event; a click, which holds until the next `question` |

Minimum time on screen. Events can arrive milliseconds apart, so the page queues them and
gives each a minimum time on screen: a `doing` 260ms; each label or arrow of a statement
190ms, then 420ms on the whole statement; a lookup 70ms; a memory stage 700ms on a hit and
420ms on a miss; a mark that lands 620ms; the verdict 200ms. With more than 3 events queued
the pauses run at 60%, with more than 8 at 30%. A page opened on a session that already ran
draws everything at once. With "reduce motion" set nothing waits and every state is still
shown; the pulse, the dashes and the landing mark stop.

A click on a data circle opens its records. A click on a record id opens all its fields.
Escape or a click elsewhere closes a popover or a panel. The band's controls are rebuilt only
when the state changes, so a click never lands on a button that was just replaced.

## Voice & Content Strategy

Plain words, engineer to engineer. The page labels what is there and says what happened; it
does not argue, and it does not say what something is not.

Fixed vocabulary:

| Say | For |
| --- | --- |
| "Worked out now" | the agent wrote and ran a query for this question |
| "From memory" | a stored query answered it |
| "From a stored conclusion" | a stored conclusion answered it |
| "Corrected" | a stored query was replaced after a person said it was wrong |
| "Changed" | the answer's rows differ from what the same stored query gave before the data changed; or the data was written to |
| "Conclusion out of date" | a stored conclusion was found, its data no longer gives what it rests on, and the agent worked the answer out again |
| "No answer" | the question ended without one; the reason follows |
| "Path in memory" | "Why this answer": the path from the answer to its stored query |
| "same as", "answered by" | a hit on a stored query, on a stored conclusion |
| "stored query", "stored conclusion" | the two things the memory keeps |
| "taught by X", "reused by Y" | who stored an item, who was answered from it |
| "Corrected by X" | on a hit, in place of "taught by", when the stored query that served it replaced another |
| "read as" | how a query read the question: its equality filters ("read as  segment = Enterprise · status = overdue"); in a correction, the old reading |
| "now" | in a correction, the new reading |
| "N earlier answers re-run" | the answers a correction ran again on the corrected query |
| "unverified, not served" | the corrected query did not pass its check; the memory keeps it and does not serve it |
| "Wrong reading?", "What did you mean?" | the control that opens a correction, and its box |
| "N queries, kept as steps" | the queries a stored conclusion keeps with it |
| "Memory" (with "Data") | the two sides of the left panel's switch; "<data title> \| Memory" |
| "More to try", "after: X" | the steps panel's second tab; on a row whose question depends on X, asked later |
| "N of M from memory" | of the "More to try" rows run so far, how many came from memory |
| "Run all N · about $X", "Run the rest N · about $X" | a batch: every question not run yet, or every tour step left, one after another; the estimate is per-question averages measured earlier |
| "Run K of N · budget left $X", "Budget spent" | the batch is cut to what the budget has left |
| "Stop · 4 of 13", "Stopping" | a batch runs; Stop ends it after the question under way |
| "Stopped", "Budget reached", "Stopped on an error" | why the last batch ended early, with how far it got |
| "how it matched" | the quiet link under a hit that opens the stages; "hide how it matched" closes it |
| "Search", "Judge", "Values", "Run", "Check", "Path" | the stages of a match, in this order; a stage not recorded is left out |
| "your reading: X", "<team>'s reading: X", "everyone's reading: X" | on a hit, whose reading of the words served it |
| "<agent> reads it as X" | on a hit, how another asker reads the same words |
| "for <asker>", "for everyone" | the choice in the "Wrong reading?" box; "for everyone" is the default |
| "N stored queries", "N conclusions", "N questions" | the memory graph's count ("queries" when narrow) |
| "stored query", "conclusion", "question", "asker", "field it reads" | the memory graph's legend |
| "Memory (Relate)" | the drawer's section with the statement Relate ran on the memory |
| "in use" | the stored item serving the answer that is running |
| "reused N×" | answers served from an item, this one included once it is served |
| "replaced" | a stored query that a correction replaced, or a conclusion a newer one replaced |
| "In words" | the agent's written answer |
| "Memory" | shuttle's graph; not "the registry", "the ledger" or "the cache" |

Rules:

- Name the agent ("finance-agent"). A question typed as yourself is tagged "you, to the
  agent".
- A control says what it does: "Run", "Ask your own", "Query", "Copy", "Mark paid", "Ask
  again", "Correct".
- A correction step is named in plain words in the steps panel and on "Next" ("Correct it:
  the other reading of enterprise", "Correct it: best-selling means revenue"); a step with no
  question of its own has a short label ("Why this answer", "The largest debtor pays").
- While a tool call runs, say it in two to four words: "Looking in memory", "Reading the
  data", "Querying the data", "Running the stored query", "Storing the query", "Storing the
  conclusion", "Correcting", "Reading the path". While a stored conclusion's queries run again
  to check it: "Checking it still holds".
- No slogans, no exclamation marks, no praise of the product, no emoji. Do not say "cheaper"
  or "more accurate".
- An error is one sentence that says what is wrong and what to do. It comes from the
  session, so it is the one place a longer sentence is allowed.
- Text from the data, the memory or the agent is set as text, never as markup.

## Components

The component tokens in the front matter are written against the light theme
(`{colors.light.*}`); the dark theme uses the same names under `colors.dark`. Borders are
given here because the format's component properties do not include them.

**Data-set switch** (`band`). Beside "shuttle": "Company · Retail · NTSB", 13px, `band-soft`;
the data set on show is `on-band` with a 2px `on-band` underline. Disabled while a question
runs or a data set loads. While one loads, "Loading Retail…" with the pulse dot follows the
names and the band hides "Run". If it cannot be opened, "Could not open it" (the reason is
its tooltip) and the page stays where it was. Hidden with `--store` or `--memory`.

**Band** (`band`, `button-run`). "Run" is the one filled button (`on-band` on `band`);
while a question runs it reads "Running" with the pulse dot and is disabled; while a batch
runs it reads "Stop" (with "· 4 of 13" for More to try) and stays enabled. When the tour is
done it reads "More to try · N" and opens that tab. Beside "n of N" an outlined "More to try"
button with its count ("16", then "5 of 8 from memory") opens the tab; it is hidden while
"Run" offers the same. "n of N" and "Ask your own" turn `on-band` while their panel is open.

**Steps panel** (`panel`). Every suggested step, in columns under the group's two-word name
("First ask", "Other words", "Correction", "Investigation", "Data changes"). A step is a
number (a tick when done) and its question, cut to two lines, or its label when it has no
question ("Why this answer", "Correct it: the other reading of enterprise", "The largest
debtor pays"); the next one has a black bar on its left. Any step that can run is a button. The foot: "$0.0027 spent · stops at $1.00" and
the theme button.

Two tabs head the steps panel when the data set has a "More to try" list: "Tour 3 of 10"
and "More to try" with its count ("12 questions", then "5 of 8 from memory"). "More to try"
uses the same columns, one per heading in this order: "Other words", "Other value", "Near
miss", "New", "Limits". A row is the question (two lines at most), the asker tag, and once run
its verdict word with a square in the verdict colour and the seconds; while it runs,
"Running". A row whose question depends on one not asked yet is at 55% opacity with "after:
step 1" or "after: customers per region", and still runs. The panel scrolls inside itself
when the window is short.

Above the columns, each tab has its batch button (filled, `ink`): "Run the rest 3 · about
$0.004" on the tour, "Run all 16 · about $0.02" on More to try. While it runs it is an
outlined "Stop" with the pulse dot and "4 of 13"; every other run control is disabled as for
one question, and the data-set switch waits. Items run in list order, each exactly as its
own click runs it (a tour step that cannot run yet stops the batch); a row that depends on an
example question of the ask box has that question asked first. The server runs the
batch, so a reload shows it going on and never runs an item twice. Each result stays on
screen at least 1.5 s before the next question starts; in a batch the left panel keeps a view
at least 1.2 s before it switches again, and a click on Data or Memory holds for the whole
batch.

**End of the tour** (right column). Above the last answer, a framed row: "MORE TO TRY 16
questions left", "Run all 16 · about $0.02" (filled) and "Pick one" (outlined, opens the
tab). Hidden while anything runs and once every item has run.

**Ask box** (`panel`, `text-input`). Who asks (the tour's agents and "another-agent"), a text
field ("Ask about the data"), "Ask", three example questions as buttons, and a full-width
outlined row "More to try · N questions ›", which opens that tab.

**Data graph** (`data-node`). At rest: `node` circles with a `line-strong` outline, name and
count under each, `edge` arrows. Lit: outline, tint and arrow in the meaning colour, a
numbered badge, the type's name on the arrow. A click opens a popover: the live count
("1,492 Invoice"), three records read from the store at that moment, "live sample". While a
question runs it says "After this question."

**Caption.** Under the question of a suggested step, the step's `caption` (at most eight
words); when it has none, the first sentence of what to look for (`look_for`). 13px in
`soft`, two lines at most; the whole `look_for` is its tooltip.

**Rail.** Three stations, Memory, Data, Answer, joined by bars. One fact each: Memory "miss",
"hit", "looking", "conclusion changed" or "stored query corrected"; Data the statements run
on the data so far, one unit throughout ("N statements"); Answer the rows ("26
rows", "storing", "in words" when the answer has no rows, "none"). Shown on a miss only, and
not for a correction, which shows the correction block in its place.

**Match** (`chip-stored`). On a hit, in place of the question: the new question, a green
rule to "same as" (or "answered by"), the stored question (or the conclusion's title),
"taught by X · when" ("Corrected by X", in `corrected`, when the stored query replaced
another), then "in use" while the answer runs and "reused N×" once it is served
(N includes this use), and a chip with a ringed mark, "stored query" (or "stored
conclusion") and its state when it is not verified. The chip names the stored item that
served the answer, as `closing`'s `match` gives it. A click on the chip opens the stored
item.

**Skipped chips** (`chip-skipped`). Under the match, struck through, dashed: what the question
that taught the stored item took beyond what this one took. They are derived from `figures`,
which the server counts off each question's steps (statements on the data, lookups apart;
tool calls by name; model turns). When an item is stored, the session keeps the figures of
the question that stored it. On a hit, `match.taught` is those figures and `match.now` this
question's:

- "schema read" when the teaching question called `schema` more often;
- "n lookups": the difference in value lookups;
- "query written" or "n queries written": the difference in `run` calls;
- "query stored" or "n items stored": the difference in `remember` plus `note` calls (named for what they did, so a hit whose result check ran shows no struck "check");
- "n model turns": the difference in turns.

Under them, "N statements run, M skipped": N is this question's statements on the data, M
the teaching question's minus N. A chip is shown only when its difference is above zero, and
the block only when M is. When the item was stored in an earlier session (`--keep`) its
figures are not known, and the block is left out.

**Verdict line.** A square and the word in the tone colour, the seconds, the cost in small type
(its tooltip splits agent and memory judgments), and "Query". When the answer has no written
text, "Wrong reading?" sits here instead of on the "In words" header.

**Conclusion out of date.** When a `find` found a stored conclusion whose data changed
and the agent worked the answer out again, the verdict is "Conclusion out of date" in
`changed`, not "Worked out now". Under it, the memory's own line on what differed (the
`CHANGED:` line of the step, up to three lines, `fact` in `changed`), then the new answer. The
answer box's foot says "stored conclusion changed".

**Read as** (`read-as`). Under the verdict of an answer, one line: "read as" and the query's
equality filters, at most three, joined by " · " ("read as  segment = Enterprise · status =
overdue"). From the `step` event's `filters`. Not shown for a correction or a failure.

**Wrong reading?** A quiet underlined control at the right of the "In words" header, on the
last answer of an agent when a correction can run. It opens a one-line box under the verdict,
"What did you mean?", a two-way choice "for <asker>" / "for everyone" (default everyone) and
"Correct"; that sends a correction as the asker. "for <asker>" sends `/correct --for me TEXT`.

**Correction block** (`correction-was`, `correction-now`). In place of the rail, for a
correction: the phrase at issue in quotes; a line "read as" with the old reading and the old
figure struck through; a line "now" on `corrected-tint` with the new reading and the new figure
in `corrected`; "unverified, not served" in `changed` when the corrected query is not served;
then "N earlier answers re-run", each as the asker's tag and old figure → new figure (more
than three fold behind "+n"). The readings come from the server (`web.correction`): the
equality filters only one of the two stored queries has; else the two fields the memory's own
note names; else the person's text as "now". The block and the match carry a "for
you" or "for everyone" tag (`scope`, `reading_for`).

**Memory graph** (`memory-node`, `memory-node-stored`, `memory-node-corrected` give its
fills and rules). The other side of the left panel's switch (buttons `Data` and `Memory`, the
count beside them). Hairlines and names on a halo, as on the data graph. Node kinds: stored
query (square), stored conclusion (diamond), question (small dot, labelled when lit or
hovered), asker (dark tag), field it reads (ring). A stored query carries "N×" for its
answers and "+n questions" when more than 6 questions fold. Lines are the memory's own
relationships (`PHRASING_OF`, `USES`, `CORRECTS`, `SUPERSEDES`, `ALTERNATIVE_TO`,
`READS_AS`) or a run of them through a folded node, named "GOT › ASKED_BY" or "GOT ›
FROM_QUERY › INSTANCE_OF"; a name shows only on a lit line. Lighting:

- a new stored query: indigo, with the fields it reads;
- a hit: asker, question, stored query and fields in green, amber when the stored
  conclusion is stale;
- a correction: the new stored query in plum (`memory-node-corrected`), the old one hollow
  (`sunken`), `CORRECTS` lit, the questions re-run;
- a superseded conclusion and `SUPERSEDES`: amber;
- `READS_AS` and `ALTERNATIVE_TO`: lit on a hit served by a scoped reading.

The key under it: stored query, conclusion, question, asker, field it reads. A click on a node
opens a popover with its details (an answer, its evidence, decisions and steps are listed
there, not drawn). Positions are kept between updates.

**Stages** (`fact`, `caps`). "Why this answer", and the quiet "how it matched" link under any
hit, show numbered stages in the right column. One line each: the number, the name, one fact.
A line with a statement opens to the exact Relate statement with "Copy"; a line for a model
decision (Judge, Values, Check) opens to what was recorded about it (choice, p, other
options, model, method, decision id); Fresh opens to its counts; Serve does not open. A
stage that was not recorded is left out; nothing is reconstructed. A hit on a stored
conclusion lists the stored-query stages first (Search, Judge "none fits"), then the
conclusion's: Search ("conclusions · N found"), Judge (`finding_fits`, p, model, or "same
words · no model call"), Fresh ("N queries re-run · same rows") and Serve.

- Search: "no index search · all N to the judge" when few stored queries are held; else the
  fused index search with its arms (text, vector, graph via the fields) and the top three
  candidates with their fused rank. The vector is a hashed bag of words: say "vector" for the
  arm, never "semantic" or "embedding".
- Judge: "fits", p, the model, the runner-up with its p, or "none" with its p.
- Values: each `$param = value`, where it came from, p.
- Run: rows and milliseconds.
- Check: p and "passed", or "skipped · p ≥ threshold" (else the server's own line).
- Path: the `SHORTEST` or variable-length path statement and its milliseconds.

**Reading tag** (`rtag`). On a hit, under the stored question: "your reading: X", "<team>'s
reading: X" or "everyone's reading: X" in a ringed tag (plum when it is yours), and, when
another asker reads the words differently, a quiet line "ops-agent reads it as plan tier".
From `readings` on the ask `step` event and on `closing`.

**Correction title.** A correction step's title is short ("Correct it: enterprise = plan
tier", "For ops-agent: enterprise = plan tier"); the full text is one click away ("full text").

**Kept as steps.** Under "In words" for an answer that stored a conclusion: "N queries, kept as
steps", then up to five step titles, numbered. The written answer leads; the rows are behind
"rows".

**In words.** The agent's written answer, between the verdict line and the answer box, on a
`line-strong` rule at its left. A header in `caps` at 11px, "In words", with a chevron folds the
section away; that choice is kept for the session. Open, it shows three lines and "more",
which opens the rest in place ("less" closes it). When the answer has no rows, half or more
of its rows hold a list, or it stored a conclusion, the section leads open and a "rows" link shows the rows ("hide
rows" hides them).

**Answer box** (`answer-box`). Quiet column heads (11px mono, `soft`), then one row per
answer row: its number, the column that names it (the first column of words, before ids and
figures), up to two more values in small mono, the measure large, and a chevron. The measure
is the last column whose values are all figures and whose name is not an id, code, key,
number, year, month, type, category or class. A cell holding a list of maps reads "N items";
the chevron then opens a small table of them under the row (`sunken`, mono, the column names
as heads, "+n more" past the first items). A list of plain values is joined with commas.
Nothing is shown as JSON. The foot: "+n more", and on the right, in `changed`, what changed.
A failure is shown in the box in `error`.

**Records behind a row** (`records`). A chevron opens the records behind the row, read from
the store now (`graph/records.py`, `behind`). The row's own text and whole-number values are
looked up as field values of the labels the query names, first label first:

- One node holds one of them: that is the row's record. The records shown are the nodes of
  the query's last other label (the data set's editable label when the query names it),
  reached from it through the query's relationship types (up to 3 hops), at most 200 read.
  When some hold a value the query compares with (its quoted literals and parameters), only
  those are kept, and the total line says so ("status overdue"). A numeric field of them that
  adds up to a figure in the row is shown as the total ("10,698.80").
- Several nodes hold it: the row is a group: "N Label records · field value" and the first
  two.
- None: "A computed row." and the row's columns with their values.

Each record shows its id (a click opens all its fields), two fields (the compared one first,
then a state, an amount, a date) and, on the editable label, the edit button.

**Edit button.** Company data: "Mark paid" on an Invoice (it shows "paid", disabled, on one
already paid or just edited). Retail: "Cancel order" on an Invoice ("cancelled" after; none on
a cancellation, whose id starts with "C"). NTSB and your own store are read-only: no button.
The edit is written to the session's working copy, from any answer row opened to its
records; the question on screen stays. After it, the answer box's foot says what changed and
shows "Ask again", which asks the same question as the same agent; any opened rows are read
again with the query's filter kept.

**Changed answer.** When the same stored query answers after a change and its rows differ
from the rows it gave before, the verdict is "Changed". A changed row keeps its place when
that place is on screen and is shown first when it has fallen below it, on `changed-tint`, the old figure struck through beside the new one; rows that are gone are
struck through; at most 5 such rows. The foot names the change.

**Memory line** (`memory-mark`). "Memory", then "empty", "storing first query" or "N stored ·
reused M×" (plus "kept from earlier" with `--keep`), the marks, and a chevron. M counts every
use served, this question's included once it is served. Under it, a one-line key in 11px
mono: a square "stored query", a diamond "stored conclusion", then only the states present:
"in use", "corrected", "changed", "unverified" and "replaced" (hollow). Under that, for an
item just stored: "taught by X · reused by Y, Z" (on a hit the match says it instead). The
chevron opens the shelf: one column of stored items, newest first, each with its mark, title,
state and times reused ("in use" while it serves the running answer); a changed item on
`changed-tint`. A stored query that replaced another reads "Corrected"; the one it replaced
sits under it, indented and struck through, state "replaced". A conclusion that replaced
another has the old one under it the same way. The shelf scrolls with a visible scrollbar. A
click opens the item: state, who taught it, times reused, by whom, the fields it reads, its
query or its text.

**Data key.** One line under the data graph, 11px mono in `soft`: two `node` circles, "a kind
of record, sized by count"; two numbered `worked` badges joined by a dashed line, "what this
query touched".

**Query drawer** (`drawer`). "Query", "Copy", "N statements on the data: N queries, N
lookups" (only when statements ran on the data, so not for "why"), then the terminal command that runs the same query on the session's data file,
`$ uv run shuttle store query <file.rl> '<cypher>' --params '<json>'`, with its own "Copy".
Under it the Cypher, wrapped, and its parameters as `$p1 = overdue`. The command opens the
file read-only, so it works while the page is running. Under a rule, "Memory (Relate)": what
Relate ran on the memory graph for one step of the question, with "Copy" and "N statements,
M ms", then its statements: up to two that search an index or follow a path. The step shown
is the first with such a statement (a note line names what it does); when no step has one,
the first step that ran statements on the memory, with its largest read under "-- no index
search or path in this step".

**Popover** (`popover`). One at a time, placed beside the click and kept inside the window.

**Notice.** `error` on `error-tint`, one sentence. A failed start shows only the title and the
notice; a lost session says "The session stopped. Start it again: uv run shuttle try --web".

## Do's and Don'ts

- Do keep three things on screen: a graph on the left, the question with its answer, the
  memory line. Don't add a fourth; put it behind a click. The memory graph takes the data
  graph's place through the switch (on its own for "why", a correction, a hit and a newly
  stored query); the two never sit side by side.
- Do drive every highlight from an event the server sent. Don't animate anything else.
- Do give every event its minimum time on screen, in the order it arrived.
- Do count skipped work from `figures`. Don't show a skipped count that was not measured;
  leave the chips out instead.
- Do read records from the store when they are opened. Don't claim records for a computed
  row.
- Do use a meaning colour only for its meaning.
- Don't write a paragraph, a sentence over about seven words, or a "this is not X" phrase.
- Don't draw single records on the data graph. It is the schema, with counts.
- Don't use monospace for prose, or rounded corners.
- Don't load a font, a script or anything else from the network. The page is one file and
  works offline.
- Do keep each key to one line, and list only the states present.
- Don't bring back what was taken out: a second graph for the memory shown beside the data
  graph on every question, step cards, the strip
  of earlier questions, the statement line under the data graph, a popover for the agent's
  written answer.
