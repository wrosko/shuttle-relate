---
version: alpha
name: shuttle live session
description: >-
  Design rules for the page served by `shuttle try --web` (src/shuttle/session/page.html), and
  the wording it shares with the terminal session. Light is the default theme.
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
typography:
  title:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 20px
    fontWeight: 650
    lineHeight: 1.3
  question:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 18px
    fontWeight: 600
    lineHeight: 1.35
  answer:
    fontFamily: system-ui, -apple-system, "Segoe UI", sans-serif
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.55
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
  column-main: 860px
  column-side: 340px
motion:
  expand:
    duration: 120ms
    timingFunction: ease-out
  pulse:
    duration: 1200ms
    timingFunction: ease-in-out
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
  question-unit:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    rounded: "{rounded.lg}"
    padding: 16px
  question-unit-collapsed:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink-soft}"
    rounded: "{rounded.md}"
    padding: 8px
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
  path-node:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: 8px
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
`tests/test_session.py` checks that every colour here appears there.

## Overview

The page shows a live session: a real agent answers questions about a company's data through
shuttle, and the memory fills up as it goes. The reader is an engineer who has never seen
shuttle. For each question they should be able to tell in one look:

1. who asked, and what,
2. what the answer is,
3. whether it was worked out now or came from memory, how long it took and what it cost.

Only then, if they want, how the agent got there, and after that what the memory graph did.
Those are the three levels of everything on the page:

- **Level 1, the result.** The question, the verdict line and the answer. Always visible for
  the current question. Largest type on the page.
- **Level 2, the work.** What the agent did, one line per action, in order, with the query and
  rows of the action that produced the answer. Visible for the current question, folded for
  earlier ones.
- **Level 3, the machinery.** Relate statements, statement counts, probabilities from checks,
  node and relationship counts, the split of cost between agent and memory. Never at level 1
  or 2. Always one click from the question it belongs to, under a control that names it
  ("Relate statements").

The look is a plain working tool: a light page, white cards, dark text, one accent per
meaning. Nothing decorative.

## Colors

Light is the default and is what the README screenshots and the video show. Dark is the second
theme, chosen with the button in the header; the choice is remembered in the browser. The page
does not switch by itself with the operating system setting.

Neutral roles (`background`, `surface`, `sunken`, `ink`, `ink-soft`, `line`, `line-strong`)
carry the layout. `primary` is the ink colour and is used for exactly one thing on screen at a
time: the button for the next suggested action. `link` is for controls that unfold something.

Five colours carry meaning, and are used for nothing else:

| Role | Means | Where |
| --- | --- | --- |
| `memory` | the answer came from memory (a stored query or a stored conclusion); a stored thing is being served | verdict, state marks in the memory panel, "checked now" lines |
| `worked` | the agent worked the answer out now | verdict |
| `changed` | the data is not what it was when something was stored | the "changed" line of a stored conclusion, a change to the data, state marks |
| `corrected` | a person said a stored query was wrong and it was replaced | verdict of a correction, state marks |
| `error` | something failed: a key, a provider, the store, a query | notices, a failed step |

Each has a tint for backgrounds. Text in a meaning colour sits on its own tint or on
`surface`; never one meaning colour on another's tint. Colour is never the only signal: every
coloured element also says in words what it means ("From memory", "Changed").

All text pairs meet 4.5:1 contrast in both themes. `ink-soft` is the lightest text allowed and
is not used below 12px.

## Typography

One sans family (the system UI font) for everything a person reads. Monospace is for two
things only: query text and Relate statements, and literal names quoted from the data
(`plan_tier`). Explanations, conclusions and notes from the memory are set in the sans face
even when the terminal prints them in a fixed-width column.

- `title`: the page title, once.
- `question`: the question in the current unit.
- `answer`: the agent's answer. The most comfortable size on the page, because it is what the
  reader came for.
- `body`: steps, panel text, buttons.
- `label`: small headings above groups, in sentence case. No all-caps text.
- `figure`: numbers that are compared (seconds, dollars, counts). Tabular digits.
- `code`: see above.

Numbers:

- Time is seconds with one decimal and a space before the unit: `3.8 s`. When an answer comes
  from memory and the same question was worked out earlier, both times are shown side by
  side: `3.8 s · working it out took 7.3 s`.
- Cost is dollars with four decimals: `$0.0007`. Level 1 shows one figure per question, the
  sum. The split (agent, memory judgments) is level 3.
- Counts of rows are level 2 ("26 rows"). Counts of statements, nodes and relationships, and
  probabilities, are level 3.
- Numbers in tables are right-aligned with tabular digits. Text is left-aligned.
- No number is rounded up to look better and none is shown without its unit.

## Layout

Two columns on a centred page: the main column (`column-main`) and the memory panel
(`column-side`), which stays in view while the main column scrolls. Below 1100px wide the
panel moves under the main column. The page must work at 1280 wide and be recordable at
1440 by 900.

The main column, top to bottom:

1. **The data.** One sentence, the kinds of things with counts, and how they connect folded
   away.
2. **The path.** The suggested steps as a row of numbered marks grouped under what each group
   shows, with three states: done, next, later. Under the row, one card for the next step
   only: what it is, what to look for, and the primary button. The reader is never asked to
   study a list.
3. **The questions.** One unit per question, newest at the bottom.
4. **Your own question.** Agent, text, Ask.

One question is one bounded unit: a card with the asker and question at the top, then the
verdict line, then the answer, then the work, then what to do next. When a new question
starts, every earlier unit folds to one line (asker, question, verdict, seconds, cost) and
can be unfolded again. At most one unit is open by default.

Density limits:

- Level 2 shows one line per agent action. The action that produced the answer's rows is
  unfolded (query, first rows); the others unfold on click.
- A table shows at most 8 rows, then says how many there are.
- Lines of text are at most about 80 characters long.
- The memory panel shows one line per stored query or conclusion; the full text is in the
  tooltip.
- Spacing comes from the scale (`xs` to `xxl`). Related lines are `xs` or `sm` apart, groups
  `lg`, units `xl`.

## Elevation & Depth

Flat. Cards are `surface` on `background` with a 1px `line` border and no shadow. The open
question unit has a `line-strong` border, which is the only emphasis by depth. Folded content
is indented under the control that opens it, with a 2px `line` rule on its left.

## Shapes

`rounded.lg` for the question unit and panels, `rounded.md` for buttons, inputs and path
nodes, `rounded.sm` for code blocks, `rounded.full` for verdicts and state marks. Borders are
1px. The marks in the path are circles of 22px.

## Motion & Micro-interaction

Almost none. Unfolding uses `expand`. While the agent works, one dot next to "Working" fades
in and out with `pulse`, and the elapsed seconds count up; that is the only thing that moves
by itself. With "reduce motion" set, nothing animates. The page scrolls to keep the current
unit's newest line in view while it streams, and does not scroll when the reader has unfolded
an earlier unit.

## Voice & Content Strategy

Plain words, engineer to engineer. The page says what happened, in the past tense, in the same
words every time. The terminal session uses the same words in the same order.

Fixed vocabulary:

| Say | For |
| --- | --- |
| "Worked out now" | the agent wrote and ran a query for this question |
| "From memory" | a stored query answered it |
| "From a stored conclusion" | a stored conclusion answered it |
| "Corrected" | a stored query was replaced after a person said it was wrong |
| "Changed" | the data no longer returns what a stored conclusion rests on |
| "No answer" | the question ended without one; the reason follows |
| "stored query", "stored conclusion" | the two things the memory keeps |
| "the memory" | shuttle's graph; not "the registry", "the ledger" or "the cache" |

Rules:

- Name the agent ("finance-agent"). Do not write "the user" or "the AI".
- Say what a control does: "Run step 3", "Why this answer", "Ask the same as ops-agent",
  "Say the stored query is wrong". No "Go", "Magic", "Try it".
- No ids, hashes or internal names of nodes at levels 1 and 2. Relationship names appear only
  in the path diagram and in statements.
- No slogans, no exclamation marks, no questions put to the reader, no praise of the product,
  no emoji. Do not say "cheaper" or "more accurate".
- An error is one sentence that says what is wrong and what to do.
- Do not describe shuttle as control or approval of agents. It is a memory they use.

## Components

States are listed for every component. "Running" means the agent is working on a question;
only one question runs at a time.

The component tokens in the front matter are written against the light theme
(`{colors.light.*}`). The dark theme uses the same role names under `colors.dark`, so a
component reads the same role in either theme and nothing is restated per theme. The
top-level `primary` and `on-primary` are the light values (the format requires `primary`);
`colors.dark.primary` and `colors.dark.on-primary` replace them in the dark theme. Borders
are given in prose here because the format's component properties do not include one.

**Primary button** (`button-primary`). One per screen: the next suggested step, in the path
card and under the newest answer (the same action in two places is allowed; two different
primary actions are not). Idle: `primary` on `on-primary`. Hover: 90% opacity. Running or
disabled: `button-primary-disabled`, not clickable. Error: stays idle; the error is a notice.

**Secondary button** (`button-secondary`). Other actions under an answer and example
questions. 1px `line` border. Hover: `sunken`. Disabled while running.

**Path marks.** Done: filled `ink-soft` circle with the step number. Next: filled `primary`.
Later: outline in `line-strong`. Running: the next mark shows the pulse dot. The group label
above a group whose steps are all done is `ink-soft`.

**Question unit** (`question-unit`).
- Running: asker and question; the verdict line reads "Working" with the seconds; steps appear
  one line at a time; no answer yet.
- Done: verdict line, answer, steps, actions.
- Folded (`question-unit-collapsed`): one line. Click anywhere on it to unfold.
- Error: the verdict is `verdict-error` with the reason; steps stay.

**Verdict** (`verdict-memory`, `verdict-worked`, `verdict-changed`, `verdict-corrected`,
`verdict-error`). A pill with the fixed words, followed on the same line by seconds and cost
in `figure`. At most two pills on a line (for example "Worked out now" and "Stored conclusion
had changed").

**Step row** (`step-row`). Number, what the agent did in semibold, what came back, seconds at
the right in `ink-soft`. Idle: one line. Unfolded: query in a `code-block`, parameters, rows,
notes from the memory. Failed: what came back is in `error`.

**Code block** (`code-block`). Query text and statements, wrapped, never scrolled sideways.

**Relate statements.** A `link` control under the steps of each unit: "Relate statements (n)".
Unfolded: for each step that searched an index or followed a path, what it did in words and
the statement itself; then the count and total time for the question.

**Path diagram** (`path-node`). "Why this answer" as boxes joined by lines labelled with the
relationship names: question, answer, stored query in a row; judgments, evidence and fields
hanging from the stored query. The stored query box carries its text in `code`. Below 700px
the row stacks.

**Memory panel.** Two figures (stored queries, stored conclusions), a small chart of how many
of each the memory held after each question, then one line per stored thing with a state mark:
served or current (`memory`), corrected (`corrected`), replaced or rows differed (`changed`),
unverified (`ink-soft`). Empty: "Nothing stored yet." Size of the graph is one `ink-soft`
line at the bottom.

**Text input** (`text-input`). Focus: 2px `link` outline. Disabled while running.

**Notice.** `error` on `error-tint`, one sentence. A failed start shows only the title and the
notice.

**Theme button.** Top right, text only: "Dark" in the light theme, "Light" in the dark one.

## Do's and Don'ts

- Do put the answer above the work that produced it.
- Do fold earlier questions when a new one starts.
- Do keep Relate statements one click away from every question. Don't remove them, and don't
  show their counts at level 1 or 2.
- Do show both times when an answer comes from memory. Don't state a saving the session did
  not measure.
- Do use a meaning colour only for its meaning. Don't colour for decoration or emphasis.
- Don't use monospace for prose, or grey text smaller than 12px.
- Don't add a second primary action, an image, a web font, or anything loaded from the
  network. The page is one file and works offline.
- Don't show anything the session did not do. Every figure on the page comes from the event
  that reported it.
