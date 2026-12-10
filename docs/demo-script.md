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

Browser: one window about 1440 wide, zoom 110 to 125%, no other tabs or bookmarks bar. The
page follows the newest answer by itself; the memory panel stays on the right. Record the
browser window only. The terminal is not needed on screen after the command.

## Beats

"Next" means the blue button under the last answer (the first one is the blue button in
"Things to try"). Wait for the coloured line at the end of the answer before speaking over
the result.

| # | Time | Do | Say |
| --- | --- | --- | --- |
| 1 | 0:00 | The page as it opens. Unfold "How they connect", fold it again. | "shuttle is a memory for agents that query company data. It is one Relate graph in one file. This page runs a real agent against a demo company. The memory, on the right, starts empty." |
| 2 | 0:12 | Click step 1 | "A support agent asks who has overdue invoices. The memory has nothing, so it hands back the part of the schema and the join route. The agent writes the query, runs it, and teaches it to the memory. A separate check of the rows decides whether it will be served. On the right: one stored query." |
| 3 | 0:30 | Next (step 2) | "A second agent, a new conversation, other words. The green line says it came from memory, and has both times." |
| 4 | 0:42 | Next (step 3, why this answer) | "Why this answer is a path in the graph: the question, the stored query and who wrote it, what checked it, the fields it reads. No model call. The Relate statement is under it." Unfold the statement for a second. |
| 5 | 0:54 | Next, wait, Next (steps 4 and 5) | "Enterprise is a customer segment and also a plan tier in this data. One agent picks a reading and teaches it. Another agent is served that reading." |
| 6 | 1:10 | Next (step 6, the correction) | "A person says the other reading was meant. One correction replaces the stored query, and the two answers that used it are listed, with who got them, and run again. Nothing is deleted. On the right, the old query is marked corrected." |
| 7 | 1:26 | Next (step 7); cut the wait | "A question that takes several queries. The agent keeps its conclusion with the steps behind it. It appears under stored conclusions." |
| 8 | 1:36 | Next (step 8) | "A later agent asks something close. It gets the conclusion and its steps, after shuttle has run them again: the green line, checked now." |
| 9 | 1:44 | Next, Next (steps 9 and 10); scroll up to the red line that starts `CHANGED:` | "Now the largest debtor pays. The memory is not told. Asked again, the stored conclusion is flagged as changed, and the agent redoes the steps and replaces it." |
| 10 | 1:56 | Scroll to the top: the line under the title, and the memory panel | "Ten steps, about a cent and a half. Three stored queries, two conclusions, one file. The command is in the README." |

## What is on screen at each beat

1. Title; one line with the agent, the judgment model and "spent $0.0000 of $1.00"; "What is
   in the data" with fourteen kinds of thing and their counts; "Things to try, in order" with
   five headings and the first step in blue; "The memory": 0 stored queries, 0 conclusions.
2. A card headed `support-agent asks` and the question. Four numbered lines: asked the memory
   for a stored query (not in memory; one join route, "shortest paths over the schema"),
   asked for a stored conclusion (none), wrote a query and ran it (26 rows, a table), taught
   the query to the memory (kept; "an independent check put p=0.9 on these rows"). Amber line:
   `Worked out now`. The memory panel: 1 stored query, marked `served`.
3. `finance-agent asks: Who owes us money on overdue invoices?` Line 1: `asked the memory for
   a stored query: found; run on the data now: 26 rows`. Green line: `Answered from memory`,
   the seconds, `(working it out took ... s)`. The panel: `answered 1 time from memory to
   finance-agent`.
4. `why this answer: a path in the memory graph, no model call`, then boxes joined by
   relationship names: Question, Answer, Stored query, Judgments, Evidence, Fields.
5. Step 4 ends in an amber line with one row; the answer names the reading the agent chose.
   Step 5: a green line, the same single row.
6. `the stored query for "..." is said to be wrong: enterprise means ...`. Line 3:
   `corrected the stored query once, for every agent: 2 answers marked, 2 recomputed, none
   deleted`, then the two agents and their questions. The panel: the first enterprise query is
   `corrected, not served`; a new one `by you` is `served`.
7. Three `wrote a query and ran it on the data` blocks, then `stored its conclusion with the
   steps behind it`. The panel: 1 conclusion, `current`.
8. `asked the memory for a stored conclusion: found 1`, the conclusion, a green
   `checked now: its queries still return the rows they returned then`, the three steps.
   Green line: `Answered from a stored conclusion`.
9. `Lantern Freight Ridge paid its 2 overdue invoices (10,698.80)`. Then, in step 10, a red
   `CHANGED: the data is not what it was when this was written (3 of 3 queries it rests on
   return other rows now)`, the queries again, and a new conclusion. The panel: the first
   conclusion is `replaced by a newer one`.
10. `spent $0.012.. of $1.00 on 8 questions`; the panel with 3 stored queries and 2
    conclusions, and "How it grew".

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
