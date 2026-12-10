# Two-minute video: beat by beat

The video shows the live session on its page, `uv run shuttle try --web`: a real agent, real
model calls, one subject (overdue invoices). It follows one path: a question worked out on the
data, the same question in other words answered from memory, the records behind one answer
row, one invoice marked paid, and the same question asked again. Nothing on screen is
recorded output. The recorded replay (`shuttle demo run`, `shuttle ui --demo`) is not in the
video.

The three questions take about 15 seconds of model time (in one run: 5.2 s, 3.7 s and 3.6 s).
Two minutes leaves room to speak over each result. Cut waits only: do not edit, reorder or
retype what the page shows.

## Before recording

```sh
uv sync
cp .env.example .env                       # the two keys; keep this file off screen
uv run shuttle doctor                      # both keys set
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
take. The wording of the agent's answers, the query text and the timings differ from take to
take.

Browser: one window 1440 by 900, zoom 100%, no other tabs or bookmarks bar, the page in its
light theme (the default). The page fits the window; nothing needs scrolling. Record the
browser window only.

## Beats

"Run" is the white button on the black band, beside "Next" and the next question. Wait for
the verdict word (it replaces the line that says what is being done) before speaking over
the result.

| # | Time | Do | Say |
| --- | --- | --- | --- |
| 1 | 0:00 | The page as it opens | "shuttle is a memory for agents that query company data. Left: the company's data, as its schema. Right: the question and its answer. Under it, the memory. Empty." |
| 2 | 0:10 | Run (step 1) | "A support agent asks who has overdue invoices. Memory: miss. The agent writes a query. On the left, what it touches, in order. The rows land. The query is stored: one mark in the memory line." |
| 3 | 0:35 | Run (step 2) | "Another agent, other words. Matched to the stored question, taught by support-agent. Struck through: what this answer did not have to do. From memory." |
| 4 | 0:55 | Open the first answer row (the chevron) | "Every row opens to the records behind it, read from the store now. Two overdue invoices. They add up to the row's figure." |
| 5 | 1:10 | "Mark paid" on the larger invoice | "Mark one invoice paid. That writes to the session's copy of the data. The memory is not told." |
| 6 | 1:20 | "Ask again" | "The same question, the same stored query, on the data as it is now. Changed: the old figure struck through, the new one beside it." |
| 7 | 1:40 | Optional: "Query"; copy the command | "The query that ran, and the command that runs it on the same data file. It works while the page is open." |
| 8 | 1:52 | Close the drawer | "Everything on screen ran. The command to start it is in the README." |

## What is on screen at each beat

1. The band: "shuttle", "Next" with "Which customers have overdue invoices, and how much does
   each owe?", "Run", "1 of 10", "Ask your own". Left: "Company data", "5,098 records" and 15
   circles with their counts. Right: "Run the first question." The memory line: "Memory ·
   empty".
2. Right: the tag support-agent and the question. The rail lights: Memory "miss", then Data
   (a count of statements, up to "36 statements"), then Answer ("26 rows"). The line under it says
   "Looking in memory", "Reading the data", "Querying the data", "Storing the query" while the
   seconds tick.
   Left: Customer, Subscription, Invoice light in violet, numbered 1, 2, 3, with
   `HAS_SUBSCRIPTION` and `HAS_INVOICE` on the arrows. Then "Worked out now" and the seconds
   (5.2 s in one run), the cost, "Query", and the rows (CUS-00007 Lantern Freight Ridge
   10,698.80 first, "+18 more"). A mark drops into the memory line: "1 stored · reused 0×",
   "taught by support-agent".
3. Right: the tag finance-agent; "Who owes us money on overdue invoices?", a green rule to
   "same as" and the stored question, "taught by support-agent · reused 1×", the
   chip "stored query". Under it, struck through: "32 lookups", "query written", "check", "2
   model turns", and "2 statements run, 34 skipped" (one run's figures). Left: the same three
   labels in green. "From memory" and the seconds (3.7 s in that run). The mark is green and
   ringed; "reused by finance-agent".
4. Under the first row: INV-001184 and INV-000884, "status overdue", each with "Mark paid",
   and the total line "2 Invoice records · status overdue" with 10,698.80.
5. The data graph: Invoice gets a dashed amber ring and "Changed". The answer box's foot says
   what changed ("INV-001184 marked paid (10,054.80)") and offers "Ask again".
6. The same question runs again. "Changed" in amber, the seconds. The Lantern Freight Ridge
   row comes first on amber, 10,698.80 struck through beside 644. The memory line: "reused
   2×".
7. The drawer at the foot of the right column: "Query", "Copy", "2 statements on the data: 1
   query, 1 lookup", the command `$ uv run shuttle store query ...` with its own "Copy", and
   the Cypher with `$p1 = overdue`.
8. As 6.

## Notes for the take

- Say "from memory", "faster", "skipped", "checked". Do not say "cheaper" or "more
  accurate": on single questions shuttle measured level with a plain agent and not cheaper
  (README, Results).
- Beat 3: read the figures off the screen. The skipped counts are measured for this session
  and differ from take to take; do not round them.
- Beat 5: the change is written to the session's working copy of synthetic data. The memory
  is not told about it.
- Beat 6: ask again once. After its rows change, the stored query is answered once with low
  trust and is then not served until an agent teaches it again (the chip may say
  "unverified"); a second "Ask again" is worked out on the data. See
  [live-demo.md](live-demo.md#where-it-falls-short).
- If a take goes wrong (step 2 is not matched to the stored query, or step 1's query is
  stored unverified), stop with Ctrl-C and start again. How often that happened in the
  checked runs: [live-demo.md](live-demo.md#how-it-was-checked).
- The other suggested steps (why this answer, the correction, the investigation and the data
  change under a stored conclusion) run from "n of N" on the band. They are not in this
  video.
- Leave out of the video: `--data ntsb`, the MCP configuration, the terminal session, the
  replay and the explorer page.
