# Two-minute video: beat by beat

One thread: an agent works out a query, another agent reuses it, an answer is traced to why, a
wrong stored query is corrected and the answers that used it are listed and recomputed. Then
one beat on findings. Everything is the recorded memory, offline, no key. Ten beats, 1:54 in
all. No live ask: it needs keys and several seconds of waiting.

## Before recording

```sh
uv sync && uv run shuttle demo setup
uv run shuttle ui --demo --port 8765 --no-open
cp data/memory.rl /tmp/memory-copy.rl    # for beat 8; copy again before each take
```

Browser: one window, 1440 by 900, zoom 100%. Terminal: a second window in the repository,
wide enough for long lines, with this command typed and not yet run:

```sh
uv run shuttle recall 5187b393 --ledger /tmp/memory-copy.rl --store data/company.rl \
  --correct-with 42b42626 --by data-lead --recompute
```

Start at `http://127.0.0.1:8765/#/?theme=light`. The button at the bottom of each step, or the
right arrow key, goes to the next one. The explorer and the command can run at the same time:
the explorer works on its own copy of the memory.

## Beats

| # | Time | Screen | Do | Say |
| --- | --- | --- | --- | --- |
| 1 | 0:00 | `#/?theme=light` | Nothing | "shuttle is a shared memory of the queries agents write over company data, kept in one Relate graph." |
| 2 | 0:10 | `#/step/1?theme=light` | Nothing | "finance-bot worked out this query. support-bot asked something similar in other words and got the answer from memory." |
| 3 | 0:22 | same page | Open "Show more", scroll to "Show the Cypher query behind this picture", open it | "Each answer links to its stored query and the fields it reads. This picture is one Cypher path query." |
| 4 | 0:36 | `#/step/2?theme=light` | Nothing | "This stored query read Enterprise as a plan tier. Five answers used it. shuttle noted that Enterprise is also a customer segment." |
| 5 | 0:50 | `#/step/3?theme=light` | Nothing | "Another agent's query reads it as the segment. It is two hops away in the graph." |
| 6 | 1:00 | `#/step/4?theme=light` | Nothing | "One correction puts that reading in place. The five answers are found by one path query and recomputed, with no model call." |
| 7 | 1:14 | same page | Point at the note under the number | "It is a second reading, not ground truth. A person or agent still decides." |
| 8 | 1:20 | terminal | Run the `recall` command | "The same from the command line, on a copy: five answers listed, each recomputed." |
| 9 | 1:30 | `#/findings?theme=light` | Click "Active customers at churn risk", scroll to "How it was reached" | "An agent can also keep a finding: the conclusion, the answers it rests on, and its steps, dead end included. If those rows change, it is flagged." |
| 10 | 1:44 | README on github.com, "Results" | Scroll to the table | "On single questions it is level with an agent writing its own queries. The repository runs offline." |

## What is on screen at each beat

1. The sentence "A shared memory of the queries agents write.", five boxes (finance-bot,
   ops-bot, support-bot, 66 stored queries, company.rl), "3 agents, 225 questions, recorded and
   not edited."
2. "One agent's query answered another agent." Question, answer (9 rows), stored query by
   finance-bot, 9 fields; "18 questions from 3 agents were answered by this stored query." The
   question support-bot asked is recorded as it was ("What is ga in Larkspur Vault?").
3. The full path (question, answer, stored query "Taught by finance-bot", the fields), then the
   Cypher statement.
4. "One stored query read “enterprise” as Subscription.plan_tier." "Enterprise" and the two fields
   it is a value of; "5 answers used this query: finance-bot 3, support-bot 2."
5. Two stored queries joined through `Subscription.billing_cycle`; "2 hops between the two stored
   queries".
6. Old and new stored query, "5 marked, all kept", "5 recomputed", "0 model calls", and the two
   row totals (ARR 209,706 against 187,404).
7. The same page; the note "It is a second reading, not ground truth".
8. "5 answers recomputed with stored query 42b42626, no model call", then one line per answer:
   old id, new id, 2 rows. The new ids differ on every take.
9. The finding, "Still supported: all 2 queries it rests on return the rows they returned
   then.", and three steps; step 2 reads "Count tickets with an escalated tag by status · empty
   · dead end".
10. The results table.

## Notes for the take

- Say "note" and "the other reading", not "error detection". In this memory 3 of the 7 notes
  are false alarms and 3 wrong answers carry no note ([demo-memory.md](demo-memory.md)).
- Beats 6 and 7: the correction puts another agent's reading in place. Do not say it is now
  correct. The two totals show that the readings differ, not which is right.
- Beat 9: the demo's findings all read "Still supported"; the flag is said, not shown. What was
  measured: every stored finding whose underlying answers changed was flagged
  ([findings.md](findings.md#a-stale-finding)). Do not present `rerun`; agents rarely used it.
  If a number is spoken, use "more facts right on follow-on tasks, at about twice the cost".
- Beat 10: say "level". Do not say "more accurate" or "cheaper"; on clean data it was neither.
  If one more number is spoken, use one with its n and no comparison adjective, for example
  "with stored field meanings on a badly named schema, 77 of 100 right against 60 without".
- Every number on screen in beats 1 to 7 is read from the memory file;
  `uv run shuttle demo run` prints the same ones.
- `?theme=light`, `?names=1` (Relate labels on the boxes) and `?query=1` ("Show more" and the
  Cypher panel open) go after the hash route, for example `#/step/1?theme=light&query=1`.
- Left out to keep one thread: step 5 (the whole memory as a graph) and step 6 (a field rename
  stops the 20 stored queries that read it). Either can replace beat 10 if the take runs short.
- Leave out of the video: the legend, the replay slider, "More controls", trust levels, the
  list of MCP tools, costs, the theme and label switches.
