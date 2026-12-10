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
light theme (the default). The page fits the window; nothing needs scrolling. Record the
browser window only.

## Beats

"Run" is the white button on the black band, beside "Next" and the next step. Wait for the
verdict word (it replaces the small grey line that says what is being done) before speaking
over the result. Read every figure off the screen.

1. **Open.** Do: nothing; the page as it opens. Say: "shuttle is a memory for agents that
   query a graph database. Left, the data as its schema. Right, the question. The memory is
   empty."
2. **Step 1, a miss.** Do: Run. Say: "support-agent asks who has overdue invoices. Memory:
   miss. The agent writes a query; the path lights in the order it names the data. Worked out
   now. The query is stored: one mark in the memory line, and the left panel switches to
   Memory: the new stored query, the fields it reads, lit."
3. **Step 2, a hit.** Do: Run, then open "Query" once the verdict is in. Say: "finance-agent,
   other words. Same as the stored question, taught by support-agent. Struck through is the
   work it did not repeat. From memory. In Memory, the path lights from the asker through the
   question to the stored query and its fields." Open "how it matched" for the stages:
   with few stored queries held, Search says "no index search" and the judge sees all of them;
   later it is a fused index search. Point to a stage's statement only if it is there (see
   the notes).
4. **Step 3, why.** Do: Run, then open "Query". Say: "Why this answer. Right: the stages of
   the match, Search, Judge, Values, Run, Check, Path; open one for its Relate statement.
   Left: Memory, with the path from the asker to the stored query and the fields it reads
   lit. The statement Relate ran for this path is in the drawer."
5. **Steps 4 and 5, a reading.** Do: Run step 4, then step 5. Say at step 4: "Enterprise is a
   customer segment and also a plan tier here. Under the verdict: how the query read it."
   Say at step 5: "ops-agent asks in other words and is served the same reading from memory."
6. **Step 6, the correction.** Do: Run. Say: "A person says the other reading was meant. The
   old reading, struck through, and the new one, with its figure. The earlier answers that
   used it are listed and run again. On the left, in Memory: the two stored queries joined
   by CORRECTS, the new one plum, the old one hollow. Nothing is deleted."
7. **Steps 7 to 10, a stored conclusion.** Do: Run step 7 (cut the wait), then step 8, step 9
   and step 10. Say at step 7: "An investigation, kept as a conclusion with its queries as
   steps." At step 8: "Another agent is answered from the stored conclusion." At step 9: "The
   data changes: the largest debtor pays. The memory is not told." At step 10: "The same
   question. The stored conclusion is out of date, so it is not repeated: the memory says what
   differs, the agent works it out again and stores the new one."
8. **The shelf.** Do: open the memory line's chevron. Say: "Everything the memory kept. The
   corrected query, with the one it replaced under it. The new conclusion, with the old one
   under it. Every item on this page ran."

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
   matched". Left: the data's labels in green while the stored query runs, then Memory:
   asker, question, stored query and its fields in green. "From memory". The drawer: "Query", the Cypher and its parameters, the terminal command,
   and "Memory (Relate)" with the statement count and the statement.
4. Left: Memory, with asker, question, stored query and its fields lit and the lit lines
   named (for example "GOT › FROM_QUERY › INSTANCE_OF"). Right: "Why: " and the question,
   "Path in memory", and numbered stages (Search, Judge, Values, Run, Check, Path), each
   opening to its statement with Copy; a stage that was not recorded is absent. The drawer:
   the stored query and "Memory (Relate)".
5. Step 4: the data graph is back, "Worked out now", "read as" with the reading the agent
   chose (`segment = Enterprise` or `plan tier = enterprise`, with `status = overdue`), and
   "Wrong reading?" at the right of "In words". Step 5: a hit, "From memory", the same "read
   as" line.
6. Right: "you, to the agent", the correction, the caption. The phrase "enterprise" in
   quotes; "read as" with the old reading and its figure struck through; "now" with the new
   reading and its figure in plum; "N earlier answers re-run" with each agent's tag and old →
   new figure. "Corrected". The step's title is short ("Correct it: enterprise = plan
   tier"). Left, in Memory: the corrected stored query in plum and the replaced one hollow,
   joined by `CORRECTS`; the re-run questions lit. The memory key adds "corrected" and
   "replaced".
7. Step 7: "Worked out now", "In words" open, "N queries, kept as steps" with the step titles,
   the rows behind "rows"; a diamond lands in the memory line. Step 8: "answered by" the
   conclusion's title, the chip "stored conclusion", "From a stored conclusion". Step 9: a
   dashed amber ring and "Changed" on the label that was written to, and the verdict
   "Changed". Step 10: "Checking it still holds" while the stored conclusion's queries run
   again, Memory "conclusion changed", then "Conclusion out of date" in amber, the
   memory's line on what differed, the new answer and its kept steps.
8. The shelf, newest first: the new conclusion with the replaced one indented under it, the
   "Corrected" stored query with the "replaced" one indented under it, each with its times
   reused.

## Notes for the take

- Say "from memory", "skipped", "checked", "corrected". Do not say "cheaper" or "more
  accurate": on single questions shuttle measured level with a plain agent and not cheaper
  (README, Results).
- Beat 3, the Relate statement. The drawer's "Memory (Relate)" section shows one step of the
  question: the first whose statements search an index or follow a path, else the first
  step's largest read ("no index search or path in this step"). In the last run checked, the
  hit's step carried no search note, and the search statement showed on step 1's miss
  instead. Open the drawer before saying "the statement is here". If it says "no index search
  or path", say only that Relate ran the search in one statement, and show it on step 1 if
  you want it on screen. The one statement is the hybrid search in
  `src/shuttle/graph/retrieval.py` (`HYBRID`); without a question vector it runs full-text and
  graph only.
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
