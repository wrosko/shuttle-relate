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
uv run shuttle try --web                   # one full practice run; about $0.013; Ctrl-C to stop
```

Then start the take:

```sh
uv run shuttle try --web
```

The page starts from an empty memory and a fresh working copy of the data, so every take
begins the same way. The wording of the agent's answers, the query text and the timings
differ from take to take. In step 4 the agent chooses one of two readings by itself; the
script works for either.

Browser: one window 1440 by 900, zoom 100%, no other tabs or bookmarks bar, the page in its
light theme (the default). The page fits the window; nothing needs scrolling. Record the
browser window only.

## Beats

"Run" is the dark button under the left graph: "Run step N" with the question on it. Wait
for the verdict (the coloured pill under the question) before speaking over the result.

| # | Time | Do | Say |
| --- | --- | --- | --- |
| 1 | 0:00 | The page as it opens | "shuttle is a memory for agents that query company data. Left: the company's data, as its schema. Right: shuttle's memory, one Relate graph, empty." |
| 2 | 0:12 | Run step 1 | "A support agent asks who has overdue invoices. The agent writes a query. On the left, what the query touches, in order. On the right, the question, the answer, and the query the memory keeps." |
| 3 | 0:30 | Run step 2 | "A second agent, other words. The right side moves first: the stored query is found. Then that one query runs on the data. From memory." |
| 4 | 0:42 | Run step 3 (why this answer) | "Why this answer is a path in the graph: question, answer, query, stored query, the evidence that lets it be served." |
| 5 | 0:54 | Run step 4, wait, Run step 5 | "Enterprise is a customer segment and also a plan tier here. One agent picks a reading and stores it. Another agent is served that reading." |
| 6 | 1:10 | Run step 6 (the correction) | "A person says the other reading was meant. The old stored query is marked corrected, a new one points at it, and the two answers that used it run again. Nothing is deleted." |
| 7 | 1:26 | Run step 7; cut the wait | "A question that takes several queries. The conclusion is kept as one node, joined to every answer behind it." |
| 8 | 1:36 | Run step 8 | "A later agent asks something close. The conclusion is found, its queries run again on the data, in green: still true." |
| 9 | 1:44 | Run step 9, Run step 10 | "Now the largest debtor pays: a write, on the left. The memory is not told. Asked again, the stored conclusion is marked changed, the agent redoes the work, and a new conclusion replaces it." |
| 10 | 1:56 | Click the first stored query; close it | "Every node opens. Ten steps, about a cent and a half, one file. The command is in the README." |

## What is on screen at each beat

1. Header: "Left: the company's data. Right: what shuttle remembers." and `$0.0000 spent`.
   Five groups of steps, step 1 marked next. Left graph: 15 labels with counts. Right graph:
   lane names only.
2. Left: Customer, Subscription, Invoice light in violet with 1, 2, 3 and the relationship
   names; under the graph, "Query written now" and the query text. Right: the question tagged
   support-agent, two answers, a query and a black square (the stored query, "taught by
   support-agent"). The
   strip: "Worked out now", seconds, cost, the answer.
3. Right: the panel clears and a new question tagged finance-agent appears; the black square gets a green ring and
   green lines. Left: the same three labels in green; "Stored query, run again". The strip:
   "From memory".
4. Right only: the path from the question through answer and query to the stored query and
   its evidence, in green. The strip: "Path in memory" and counts.
5. Step 4: a new band on the right with a second black square. Step 5: that square ringed
   green.
6. Right: the square from step 4 ringed plum with "Corrected"; a
   new square below it; a plum line `CORRECTS` between them; new answers for both earlier
   questions. The strip: "Corrected".
7. Left: three or more queries light in turn, earlier ones staying as thinner paths. Right:
   several answers and a diamond (the stored conclusion) with a line to each.
8. Right: the diamond ringed green. Left: its queries in green; "Stored conclusion, run
   again".
9. Step 9: left, the path in amber and Invoice with a dashed ring and "Changed"; the strip:
   "Changed" and who paid. Step 10: the first diamond marked "Changed" and then "Replaced",
   an amber line `SUPERSEDES` from a new diamond below; the strip: "Worked out now" and
   "Changed".
10. A popover on the stored query: served, written by support-agent, the fields it reads, its
    text. Earlier questions: ten lines with verdict, seconds and cost.

## Notes for the take

- Say "from memory", "faster", "checked". Do not say "cheaper" or "more accurate": on single
  questions shuttle measured level with a plain agent and not cheaper (README, Results).
- Beat 3: read the two times off the screen (`3.9 s · first time 6.9 s`). Do not round the
  difference up; in the checked runs it was between two and five seconds.
- Beat 6: the correction puts another reading in place. Do not say it is now correct. The
  session takes "the other reading" from whichever one the agent stored; say "a person says",
  which is what the screen says.
- Beat 9: the change is written to the session's working copy of synthetic data.
- In step 7 a grey "Reminded once" may appear beside the verdict: the session reminded the
  agent to store its conclusion. It is part of the session; leave it in.
- If a take goes wrong (a reworded question is not matched, or no conclusion is stored in
  step 7), stop with Ctrl-C and start again. How often that happened in the
  checked runs: [live-demo.md](live-demo.md#how-it-was-checked).
- If the video runs long, shorten inside beats 5 to 7 in the edit; keep beats 2, 3, 8 and 9
  whole (reuse, and a conclusion checked against changed data).
- Leave out of the video: `--data ntsb`, the MCP configuration, the terminal session, the
  replay and the explorer page.
