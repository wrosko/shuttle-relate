# Two-minute video: beat by beat

One browser window, 1440 by 900, light theme, zoom 100%, the recorded memory, no key. Nine
beats in the story's order, each with the address, what to do and at most 15 words to say.
No live ask: it needs keys and several seconds of waiting, and the recorded memory already
shows reuse.

Before recording:

```sh
uv sync && uv run shuttle demo setup
uv run shuttle ui --demo --port 8765 --no-open
```

Start at `http://127.0.0.1:8765/#/?theme=light`. The button at the bottom of each step, or
the right arrow key, goes to the next one.

| # | Time | Address | Do | On screen | Say |
| --- | --- | --- | --- | --- | --- |
| 1 | 0:00 | `#/?theme=light` | Nothing | The sentence and the five boxes: three agents, 66 stored queries, the company data | "shuttle is a shared memory of the queries agents write over company data." |
| 2 | 0:10 | `#/step/1?theme=light` | Nothing | Question, answer, stored query by finance-bot, its fields | "finance-bot wrote this query. support-bot asked something similar and got it from memory." |
| 3 | 0:24 | same page | Open "Show more", then "Show the Cypher query behind this picture" | The full path, then one Cypher statement | "Each answer links to its query and fields. This picture is one Cypher path query." |
| 4 | 0:38 | `#/step/2?theme=light` | Nothing | "Enterprise" and the two fields it is a value of; 5 answers | "This stored query read Enterprise as a plan tier. Five answers used it." |
| 5 | 0:52 | `#/step/3?theme=light` | Nothing | Two stored queries joined through `Subscription.billing_cycle`; 2 hops | "Another agent's query reads Enterprise as a customer segment. It is two hops away." |
| 6 | 1:04 | `#/step/4?theme=light` | Nothing | Old and new stored query, 5 recomputed, 0 model calls | "One correction recomputes all five. It is a second reading, not ground truth." |
| 7 | 1:18 | `#/step/5?theme=light` | Hover two other stored queries | The whole memory, the story's stored query lit | "This is the whole memory: three agents, 225 questions, one Relate file." |
| 8 | 1:32 | `#/step/6?theme=light` | Nothing | `Customer.name` renamed: three stopped queries and 17 more | "Before a field is renamed, the same graph lists the twenty queries that read it." |
| 9 | 1:44 | README, "Results", then the top | Scroll to the table, then to the three commands | The results rows, then `github.com/wrosko/shuttle` | "On a clean schema it is level with an agent writing its own queries. Three commands, no key." |

Beat 9 runs over 15 words; if it needs cutting, leave "three commands, no key" on screen
rather than in speech.

## Notes for the take

- Say "note" and "the other reading", not "error detection". In this memory 3 of the 7 notes
  are false alarms and 3 wrong answers carry no note ([demo-memory.md](demo-memory.md)).
- Beat 6: the correction puts another agent's reading in place. Do not say it is now
  correct; the page says "a second reading, not ground truth". The two totals on that step
  show that the readings differ, not which is right.
- Beat 9: say "level". Do not say "more accurate" or "cheaper"; on clean data it was neither.
  If one more number is spoken, use one with its n and no comparison adjective, for example
  "with stored field meanings on a badly named schema, 77 of 100 right against 60 without".
- Every number on screen in beats 1 to 8 is read from the memory file, and
  `uv run shuttle demo run` prints the same ones.
- `?theme=light`, `?names=1` (Relate labels on the boxes) and `?query=1` ("Show more" and the
  Cypher panel open) go after the hash route, for example `#/step/1?theme=light&query=1`.
- The story's older addresses still work: `#/tour/1` is the whole graph (now step 5),
  `#/tour/2` to `#/tour/5` are steps 1 to 4, `#/tour/6` is step 6.
- Leave out of the video: the legend, the replay slider, "More controls", trust levels, the
  list of MCP tools, costs, the theme and label switches, terminal output.
- The older seven-step story (two writers agree, reuse, why, rename, no guessing, teaching)
  is under "More" as "The pipeline, step by step", at `#/story/1` to `#/story/7`. It replays
  a separate ten-step recording. With keys, `uv run shuttle ui --demo --live` gives an empty
  memory and the live ask box under "Try it".
