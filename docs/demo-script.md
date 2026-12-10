# Two-minute video: beat by beat

The video shows the live session on its page, `uv run shuttle try --web`, from start to end: a
real agent, real model calls, one subject (overdue invoices) followed through ten steps.
Nothing on screen is recorded output. The recorded replay (`shuttle demo run`,
`shuttle ui --demo`) is not in the video.

The ten steps take about 60 seconds of model time (59 to 66 s in the checked runs). Two
minutes is enough if the waits are cut in the edit. Cut waits only: do not edit, reorder or
retype what the page shows.

## Before recording

```sh
uv sync
cp .env.example .env                       # the two keys; keep this file off screen
uv run shuttle doctor                      # both keys set
uv run shuttle try --web --fresh           # one full practice run; about $0.013; Ctrl-C to stop
```

Then start the take:

```sh
uv run shuttle try --web --fresh
```

`--fresh` starts from an empty memory and a fresh working copy of the data, so every take
begins the same way. The wording of the agent's answers, the query text and the timings
differ from take to take. In step 4 the agent chooses one of two readings by itself; the
script works for either.

Browser: one window 1440 by 900, zoom 100%, no other tabs or bookmarks bar, the page in its
light theme (the default). The page keeps the current question in view by itself and folds
the earlier ones to one line each; the memory panel stays on the right. Record the browser
window only. The terminal is not needed on screen after the command.

## Beats

"Run" means the dark button: "Run step 1" in the "Suggested steps" card, then "Run step N"
at the bottom of the newest card. There is one dark button on screen at a time. Wait for the
verdict (the coloured pill under the question) before speaking over the result.

| # | Time | Do | Say |
| --- | --- | --- | --- |
| 1 | 0:00 | The page as it opens. Unfold "How they connect", fold it again. | "shuttle is a memory for agents that query company data. It is one Relate graph in one file. This page runs a real agent against a demo company. The memory, on the right, starts empty." |
| 2 | 0:12 | Run step 1 | "A support agent asks who has overdue invoices. The memory has nothing, so the agent writes the query, runs it, and teaches it to the memory. Worked out now, seven seconds. On the right: one stored query." |
| 3 | 0:30 | Run step 2 | "A second agent, a new conversation, other words. From memory, and both times are on the line. Below it, the stored query and its rows." Click "Relate statements" for a second. |
| 4 | 0:42 | Run step 3 (why this answer) | "Why this answer is a path in the graph: the question, the answer, the stored query and who wrote it; under it the judgments, the evidence and the fields it reads. One Relate statement, no model call." |
| 5 | 0:54 | Run step 4, wait, Run step 5 | "Enterprise is a customer segment and also a plan tier in this data. One agent picks a reading and teaches it. Another agent is served that reading." |
| 6 | 1:10 | Run step 6 (the correction) | "A person says the other reading was meant. One correction replaces the stored query, and the two answers that used it are listed, with who got them, and run again. Nothing is deleted. On the right, the old query is marked corrected." |
| 7 | 1:26 | Run step 7; cut the wait | "A question that takes several queries. The agent keeps its conclusion with the steps behind it. It appears under stored conclusions." |
| 8 | 1:36 | Run step 8 | "A later agent asks something close. From a stored conclusion: it gets the conclusion and its steps, after shuttle has run them again. Checked now, in green." |
| 9 | 1:44 | Run step 9, Run step 10 | "Now the largest debtor pays. The memory is not told. Asked again, the stored conclusion is marked changed, and the agent redoes the steps and replaces it." |
| 10 | 1:56 | Scroll to the top | "Ten steps as ten lines: who asked, where the answer came from, seconds, cost. About a cent and a half in all. Three stored queries, two conclusions, one file. The command is in the README." |

## What is on screen at each beat

1. Title, and at the top right `$0.0000 spent` and the "Dark" button. "The data": one
   sentence and fourteen kinds of thing with counts. "Suggested steps: 0 of 10 done": ten
   numbered marks under five headings, the first one dark; under them "Step 1 of 10, next",
   the question, and the button "Run step 1". "The memory": 0 stored queries, 0 stored
   conclusions.
2. A card: `support-agent`, the question, then "Working" with the seconds while four lines
   appear under "What the agent did". When it ends: a violet pill "Worked out now", the
   seconds, the cost, "The memory kept the query, for the next agent that asks.", the answer,
   and line 3 unfolded with the query and the first 8 of 26 rows. The panel: 1 stored query,
   marked `served`, and the first column of the chart.
3. Step 1 folds to one line. New card: `finance-agent`, "Who owes us money on overdue
   invoices?", a green pill "From memory", `4.0 s · working it out took 6.6 s`, the cost, the
   answer; line 1 unfolded: "found; run on the data now: 26 rows", the stored query, the rows.
   "Relate statements (101)" unfolds a statement and one line with the count and the cost
   split.
4. "Why this answer": three boxes in a row (Question, Answer, Stored query) joined by arrows
   labelled `GOT` and `FROM_QUERY`, and three boxes hanging from the stored query, labelled
   `USED`, `ABOUT`, `USES` (judgments, evidence, fields).
5. Step 4: "Worked out now", one row; the answer names the reading the agent chose. Step 5:
   "From memory", the same single row.
6. Above the question: "A person says the stored query for ... is wrong: enterprise means
   ...". A plum pill "Corrected". The unfolded line: `corrected the stored query once, for
   every agent: 2 answers marked, 2 recomputed, none deleted`, then the two agents and their
   questions. The panel: the first enterprise query is `corrected`; a new one is `served`.
7. "Worked out now" after three or more `wrote a query and ran it on the data` lines; the
   last line, `stored its conclusion with the steps behind it`, is unfolded. The panel: 1
   stored conclusion, `current`, and the chart's columns get a green top.
8. "From a stored conclusion". Line 2 unfolded: the conclusion, a green `Checked now: its
   queries still return the rows they returned then`, and the steps that led to it.
9. "The data changed", an amber pill "Changed", `Lantern Freight Ridge paid its 2 overdue
   invoices (10,698.80)`. Then step 10: two pills, "Worked out now" and "Stored conclusion had
   changed"; in the unfolded line an amber `Changed: the data is not what it was when this was
   written (3 of 3 queries it rests on return other rows now)`. The panel: the first
   conclusion is `replaced`.
10. `$0.012.. spent`, `8 questions`; "Suggested steps: 10 of 10 done"; ten folded lines with
    their pills, seconds and costs; the panel with 3 stored queries, 2 stored conclusions and
    the chart.

## Notes for the take

- Say "from memory", "faster", "checked". Do not say "cheaper" or "more accurate": on single
  questions shuttle measured level with a plain agent and not cheaper (README, Results).
- Beat 3: read the two times off the screen. Do not round the difference up; in the checked
  runs it was between two and five seconds.
- Beat 6: the correction puts another reading in place. Do not say it is now correct. The
  session takes "the other reading" from whichever one the agent stored; say "a person says",
  which is what the screen says.
- Beat 9: the change is written to the session's working copy of synthetic data.
- In step 7 the line "(the session reminded the agent to store its conclusion, not only the
  single queries)" may appear. It is part of the session; leave it in.
- If a take goes wrong (a reworded question is not matched, or no conclusion is stored in
  step 7), stop with Ctrl-C and start again with `--fresh`. How often that happened in the
  checked runs: [live-demo.md](live-demo.md#how-it-was-checked).
- If the video runs long, shorten inside beats 5 to 7 in the edit; keep beats 2, 3, 8 and 9
  whole (reuse, and a conclusion checked against changed data).
- One optional insert at the end if there is time: click `How many customers are on each plan
  tier?`, then choose `another-agent`, type `How many customers do we have per plan tier?`
  and press Ask. In the checked run the second came from memory.
- Leave out of the video: `--data ntsb`, the MCP configuration, the terminal session, the
  replay and the explorer page.
