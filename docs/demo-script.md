# Two-minute video: beat by beat

The video shows the live session, `uv run shuttle try`, from start to end: a real agent, real
model calls, one subject (overdue invoices) followed through ten steps. Nothing on screen is
recorded output. The recorded replay (`shuttle demo run`, `shuttle ui --demo`) is not in the
video.

The ten steps take about 60 seconds of model time (59 to 66 s in the checked runs) and print about
400 lines. Two minutes is enough if the waits are cut in the edit and the long step (7) is
scrolled past. Cut waits only: do not edit, reorder or retype output.

## Before recording

```sh
uv sync
cp .env.example .env                 # the two keys; keep this file off screen
uv run shuttle doctor                # both keys set
uv run shuttle try --tour --fresh    # one full practice run; about $0.013
```

Terminal: one window, at least 110 columns and 40 rows, a large font, good contrast. Clear the
screen. Type, and do not yet run:

```sh
uv run shuttle try --fresh
```

`--fresh` starts from an empty memory and a fresh working copy of the data, so every take
begins the same way. The wording of the agent's answers, the query text and the timings differ
from take to take. In step 4 the agent chooses one of two readings by itself; the script below
works for either.

## Beats

Each "Enter" runs the next suggested step. Wait for the cost line (`... s · ...`) before
speaking over the result.

| # | Time | Do | Say |
| --- | --- | --- | --- |
| 1 | 0:00 | Run the command. The header prints: agent, memory, the two keys accepted, "it is empty". | "shuttle is a memory for agents that query company data. It is one Relate graph in one file. This is a live session: a real agent, and a memory that starts empty." |
| 2 | 0:12 | Enter (step 1) | "A support agent asks who has overdue invoices. The memory has nothing, so it hands back the part of the schema and the join route. The agent writes the query, runs it, and teaches it to the memory. A separate check of the rows decides whether it will be served." |
| 3 | 0:30 | Enter (step 2) | "A second agent, a new conversation, other words. This time the answer comes from memory: no query written. The line at the bottom has both times." |
| 4 | 0:42 | Enter (step 3, `/why`) | "Why this answer is a path in the graph: the question, the stored query, who wrote it, what checked it, the fields it reads. No model call." |
| 5 | 0:54 | Enter, wait, Enter (steps 4 and 5) | "Enterprise is a customer segment and also a plan tier in this data. One agent picks a reading and teaches it. Another agent is served that reading." |
| 6 | 1:10 | Enter (step 6, `/correct`) | "A person says the other reading was meant. One correction replaces the stored query, and the two answers that used it are listed, with who got them, and run again. Nothing is deleted." |
| 7 | 1:26 | Enter (step 7); cut the wait, scroll to the "stored its conclusion" line | "A question that takes several queries. The agent keeps its conclusion with the steps behind it." |
| 8 | 1:36 | Enter (step 8) | "A later agent asks something close. It gets the conclusion and its steps, after shuttle has run them again: still the same rows." |
| 9 | 1:44 | Enter, Enter (steps 9 and 10); stop on the line that starts `CHANGED:` | "Now the largest debtor pays. The memory is not told. Asked again, the stored conclusion is flagged as changed, and the agent redoes the steps and replaces it." |
| 10 | 1:56 | Type `/cost` | "Ten steps, about a cent and a half. The commands are in the README." |

## What is on screen at each beat

1. Seven header lines. `keys OpenRouter: accepted`, `keys Anthropic: accepted`, `it is empty`.
2. `[support-agent] Which customers have overdue invoices, and how much does each owe?` Four
   numbered lines: asked the memory (not in memory; one join route, "shortest paths over the
   schema"), asked for a stored conclusion (none), wrote a query and ran it (26 rows, a table),
   taught the query (kept; "an independent check put p=0.9 on these rows"). `worked out now`.
3. `[finance-agent] Who owes us money on overdue invoices?` `asked the memory for a stored
   query: found; run on the data now: 26 rows`. Last line: `answered from memory (working it
   out took 6.8 s)`.
4. `why this answer: a path in the memory graph (no model call)`, then one arrow per hop:
   answer, stored query, judged, value, evidence, reads.
5. Step 4 ends `worked out now` with one row; the answer names the reading the agent chose.
   Step 5: `answered from memory`, the same single row.
6. `the stored query for "..." is said to be wrong: enterprise means ...`. Line 3:
   `corrected the stored query once, for every agent: 2 answers marked, 2 recomputed, none
   deleted`, then the two agents and their questions.
7. Three `wrote a query and ran it` blocks, then `stored its conclusion with the steps behind
   it: kept: "..."` and `it rests on 3 answers; 3 steps kept`.
8. `asked the memory for a stored conclusion: found 1`, the conclusion,
   `checked now: its queries still return the rows they returned then`, the three steps.
   `answered from a stored conclusion`.
9. `Lantern Freight Ridge paid its 2 overdue invoices (10,698.80)`. Then, in step 10,
   `CHANGED: the data is not what it was when this was written (3 of 3 queries it rests on
   return other rows now)`, three queries again, and `it replaces the earlier conclusion`.
10. `8 questions: $0.01.. (agent ... on claude-haiku-5-5, memory judgments ...)`.

## Notes for the take

- Say "from memory", "faster", "checked". Do not say "cheaper" or "more accurate": on single
  questions shuttle measured level with a plain agent and not cheaper (README, Results).
- Beat 3: read the two times off the screen. Do not round the difference up; in the checked
  runs it was between two and five seconds.
- Beat 6: the correction puts another reading in place. Do not say it is now correct. The
  session takes "the other reading" from whichever one the agent stored; say "a person says",
  which is what the screen says.
- Beat 9: `/change` writes to the session's working copy of synthetic data.
- In step 7 the line "(the session reminded the agent to store its conclusion, not only the
  single queries)" may appear. It is part of the session; leave it in.
- If a take goes wrong (a reworded question is not matched, or no conclusion is stored in
  step 7), start again with `--fresh`. How often that happened in the checked runs:
  [live-demo.md](live-demo.md#how-it-was-checked).
- If the video runs long, shorten inside beats 5 to 7 in the edit; keep beats 2, 3, 8 and 9
  whole (reuse, and a conclusion checked against changed data).
- One optional insert after beat 4 if there is time: type `/relate`. It prints the Relate
  statement behind `/why`, a variable-length path with `COLLECT` subqueries.
- Leave out of the video: `--data ntsb`, the MCP configuration, the replay and the explorer
  page.
