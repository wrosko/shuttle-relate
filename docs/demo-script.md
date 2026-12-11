# The video: beat by beat

The video shows the live session on its page, `uv run shuttle try --web`: a real agent, real
model calls, the company data. It follows the suggested steps in order: a question worked
out on the data, the same question in other words answered from memory, the path in memory
behind that answer, a word with two readings and its correction, and a stored conclusion that
goes out of date when the data changes. Nothing on screen is recorded output. The recorded
replay (`shuttle demo run`, `shuttle ui --demo`) is not in the video.

Cut waits only: do not edit, reorder or retype what the page shows.

## Before recording

```sh
uv sync
cp .env.example .env                       # the two keys; keep this file off screen
uv run shuttle doctor                      # both keys set, then "try        ready: ..."
uv run shuttle try --web                   # one practice run of the beats; Ctrl-C to stop
```

Then start the take:

```sh
uv run shuttle try --web
```

The page starts from an empty memory and a fresh working copy of the data, so every take
begins the same way. `uv run shuttle try --web --keep` goes on with the memory and the data
copy of the last session instead; the memory line then says "kept from earlier", and a hit on
an item stored in that earlier session shows no skipped counts. Do not use `--keep` for the
take. The wording of the agent's answers, the query text, the reading the agent picks in step
4 and the timings differ from take to take.

Browser: one window 1440 by 900, zoom 100%, no other tabs or bookmarks bar, the page in its
light theme (the default). Each step fits the window: rows that do not fit are counted as
"+N more", a long written answer scrolls inside its own box, and the shelf and the query
drawer open one at a time. Record the browser window only.

## Beats

The video is at most 2:00 and has about 220 spoken words. It shows steps 1 to 3, the
correction (steps 4 to 6) and the data change (steps 9 and 10); steps 7 and 8 run because
step 10 needs them, and only their verdicts stay in. "Run" is the white button on the black
band. Speak over a result only once its verdict word is on screen, and read every figure off
the screen.

Cut in editing (the waits measured about 76 s across the ten steps): the agent's work in
step 1 after the path has lit, step 4 and step 6 until the verdict, steps 7 and 8 except two
seconds on each verdict, and step 10 from its first progress line to the verdict. Cut
nothing else.

1. **Open.** Do: nothing. On screen: the data set switch (Company, Retail, NTSB) and "More
   to try" on the black band; they stay out of the take. Say: "shuttle is a memory for agents
   that query a graph database. Left, the data's schema. Right, the question. The memory is
   empty."
2. **Step 1, a miss.** Do: Run. Say: "support-agent asks who owes money on overdue invoices.
   Memory: miss. The agent writes a query; the path lights in the order it names the data.
   Worked out now, and the query is stored."
3. **Step 2, a hit.** Do: Run. Say: "finance-agent asks in other words. Matched to the stored
   question, taught by support-agent. Struck through: the work it skipped. From memory."
4. **Step 3, why.** Do: Run. Say: "Why this answer: the path in memory from the asker
   through the question to the stored query and the fields it reads."
5. **Steps 4 and 5, a reading.** Do: Run step 4, then step 5. Say at step 4: "Enterprise is
   a segment and also a plan tier. Read as: the reading the agent chose." At step 5:
   "ops-agent, other words: the same reading, from memory."
6. **Step 6, the correction.** Do: Run. Say: "A person says the other reading was meant. The
   old reading and figure, struck through; the new one in plum. The earlier answers run
   again. Nothing is deleted."
7. **Steps 7 and 8.** Do: Run step 7, then step 8. Say at step 8: "An investigation was kept
   as a conclusion. Another agent is answered from it."
8. **Steps 9 and 10, the data changes.** Do: Run step 9, then step 10. Say at step 9: "The
   largest debtor pays. The memory is not told." At step 10: "The same question. The
   conclusion's queries return other rows now, so it is out of date. The agent works it out
   again and stores the new one."
9. **The shelf.** Do: open the memory line's chevron. Say: "The corrected query over the one
   it replaced; the new conclusion over the old one."

### Optional aside: the records behind a row

Record this as a separate take, from a fresh start, so that the main beats run on unchanged
data. Run steps 1 and 2, open the first answer row with its chevron, click "Mark paid" on one
invoice, then "Ask again". Say: "Each row opens to the records behind it, read from the store
now. Mark one paid. The same stored query on the data as it is now: Changed, the old figure
struck through beside the new one."

## What is on screen at each beat

Figures that depend on the run (seconds, cost, statement and skipped counts, rows, the
figures in the correction) are not given here: read them off the screen.

1. The band: "shuttle", "Next" with the first question, "Run", "1 of 10", "Ask your own".
   Left: the data's title, its record count, one circle per kind of record with its count,
   and the key under the graph. Right: "Run the first question." The memory line: "Memory",
   "empty".
2. Right: the tag support-agent, the question and a one-line caption. The rail: Memory
   "miss", Data "N statements", Answer "N rows". A grey line says what is being done while the
   seconds tick. Left: the labels the query names light in violet, numbered. Then "Worked out
   now", "read as" with the query's filters when it has equality filters, "In words", and
   the rows under column heads. A
   mark drops into the memory line, with "taught by support-agent". The left panel switches
   to Memory: a new stored query (indigo) with the fields it reads.
3. Right: the tag finance-agent; the question, a green rule to "same as" and the stored
   question, "taught by support-agent", and the chip "stored query". Under it, struck through,
   what the answer skipped, and "N statements run, M skipped", then the quiet link "how it
   matched" (Search "no index search · all 1 to the judge", Judge, Values, Run, Check).
   Left: the data's labels in green while the stored query runs, then Memory: asker,
   question, stored query and its fields in green, the lit lines named "GOT › ASKED_BY",
   "PHRASING_OF" and "USES". "From memory". The drawer: "Query", the Cypher and its parameters, the terminal command,
   and "Memory (Relate)" with the statement count and the statement.
4. Left: Memory, with asker, question, stored query and its fields lit and the lit lines
   named "GOT › ASKED_BY", "PHRASING_OF" and "USES". Right: "Why: " and the question,
   "Path in memory", and numbered stages (Search, Judge, Values, Run, Check, Path). Run and
   Path open to their statement with Copy, Judge, Values and Check to the decision as
   recorded; Search opens only when an index search ran. A stage that was not recorded is
   absent. The drawer:
   the stored query and "Memory (Relate)".
5. Step 4: the data graph lights while the agent queries, then "Worked out now", "read as"
   with the reading the agent chose (`segment = Enterprise` or `plan tier = enterprise`, with
   `status = overdue`), "Wrong reading?" at the right of "In words", and two label-figure
   rows (overdue invoices, overdue balance). The step ends on Memory: the new stored query
   lit from finance-agent ("GOT › ASKED_BY", "PHRASING_OF", "USES"). Step 5: a hit, "From
   memory", the same "read as" line.
6. Right: "you, to the agent", the correction, the caption. The phrase "enterprise" in
   quotes; "read as" with the old reading and its figure struck through; "now" with the new
   reading and its figure in plum; "N earlier answers re-run" with each agent's tag and old →
   new figure. "Corrected". The step's title is short ("Correct it: enterprise = plan
   tier"). Left, in Memory: the corrected stored query in plum and the replaced one hollow,
   joined by `CORRECTS`; the re-run questions lit. The memory key adds "corrected" and
   "replaced".
7. Step 7: "Worked out now", "In words" open, "N queries, kept as steps" with the step titles
   (or "N steps kept · M queries run now" when a kept step led nowhere), the rows behind
   "rows"; a diamond lands in the memory line. Step 8: "answered by" the conclusion's title,
   the chip "stored conclusion", "From a stored conclusion". "how it matched" lists the
   stored-query search and its judge ("none"), then the conclusion's own stages: Search
   ("conclusions · 1 found"), Judge (p and model), Fresh ("N queries re-run · same rows"),
   Serve. Step 9: a
   dashed amber ring and "Changed" on the label that was written to, and the verdict
   "Changed". Step 10: the stored conclusion's queries run again,
   Memory "conclusion changed", then "Conclusion out of date" in amber, the
   memory's line on what differed, the new answer and its kept steps.
8. The shelf, newest first: the new conclusion with the replaced one indented under it, the
   "Corrected" stored query ("re-ran 2") with the "replaced" one indented under it, each
   with its times reused.

## Notes for the take

- Say "from memory", "skipped", "checked", "corrected". Do not say "cheaper" or "more
  accurate": on single questions shuttle measured level with a plain agent and not cheaper
  (README, Results).
- Beat 3, the Relate statement. At step 2 one stored query is held, so no index is searched:
  the judge sees it directly ("no index search · all 1 to the judge"). Do not say an index
  was searched. The drawer's "Memory (Relate)" shows the statements the hit ran, with
  their count and milliseconds.
- Beat 3: the skipped counts are measured for this session and differ from take to take; do
  not round them. The match says "in use" until the answer is served; only then does the
  reuse count go up.
- Beats 5 and 6: the agent in step 4 picks either reading of "enterprise"; step 6 takes the
  other one. Say what the screen says.
- Beat 6: if the corrected query does not pass its check, the block says "unverified, not
  served". Say so if it appears.
- Beat 7: step 9 writes to the session's working copy of synthetic data.
- The optional aside: ask again once. After its rows change, the stored query is answered once
  with low trust and is then not served until an agent teaches it again; a second "Ask again"
  is worked out on the data. See [live-demo.md](live-demo.md#where-it-falls-short).
- If a take goes wrong (step 2 is not matched to the stored query, step 1's query is stored
  unverified, or step 8 is not answered from the conclusion), stop with Ctrl-C and start
  again. How often that happened in the checked runs:
  [live-demo.md](live-demo.md#how-it-was-checked).
- "Wrong reading?" opens a typed correction. It is not in the main beats; step 6 runs the
  prepared one.
- Leave out of the video: `--data ntsb`, the MCP configuration, the terminal session, the
  replay and the explorer page.
