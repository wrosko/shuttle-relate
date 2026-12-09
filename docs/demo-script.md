# Two-minute video: beat by beat

One browser window, 1440 by 900, light theme, zoom 100%. Ten beats, each with the exact
address or click and at most 15 words to say. Beats 1 to 7 are the recorded memory and need
no key. Beat 8 is one live ask and needs both keys (see the README, "Live mode").

Before recording:

```sh
uv sync && uv run shuttle demo setup
uv run shuttle ui --demo --port 8765 --no-open          # tab A: the recorded memory, no key
uv run shuttle ui --demo --live --port 8766 --no-open   # tab B: live, empty memory, needs keys
```

Tab A starts at `http://127.0.0.1:8765/#/tour/1?theme=light`. Tab B starts at
`http://127.0.0.1:8766/#/ask?theme=light`. Do one throwaway take of beat 8 first (about
$0.05), then restart tab B's server so its memory is empty again. The throwaway take warms
the writers' prompt cache, so the real take is faster and cheaper.

| # | Time | Tab and address | Do | On screen | Say |
| --- | --- | --- | --- | --- | --- |
| 1 | 0:00 | A, `#/tour/1?theme=light` | Hover the tallest stored query, then one field | Three columns: questions by agent, 66 stored queries, the fields they read; threads light up | "Three agents, 225 asks. Everything they worked out is one Relate graph." |
| 2 | 0:12 | A, `#/tour/2?theme=light` | Nothing | support-bot's question answered from a stored query finance-bot taught | "Support-bot asks. The answer comes from a query finance-bot already worked out." |
| 3 | 0:24 | A, same page | Click "Show the Cypher query behind this picture" | The path, then one Cypher statement | "Every answer keeps the path to why. That path is one Cypher query." |
| 4 | 0:36 | A, `#/tour/3?theme=light` | Nothing | The note, 5 answers, 2 agents | "Support-bot read Enterprise as a plan tier. Five answers rested on that reading." |
| 5 | 0:50 | A, `#/tour/4?theme=light` | Nothing | Two stored queries joined through `Subscription.billing_cycle` | "Finance-bot read it as the customer's segment. That second opinion is two hops away." |
| 6 | 1:02 | A, `#/tour/5?theme=light` | Nothing | 5 marked, 5 recomputed, 0 model calls; "run with Customer.segment = Enterprise" | "Correct it once. All five answers are recomputed, with no model call." |
| 7 | 1:16 | A, `#/tour/6?theme=light` | Nothing | `Customer.name` renamed: 20 stored queries stopped | "Rename a field. The twenty stored queries that read it stop being served." |
| 8 | 1:28 | B, `#/ask?theme=light` | Click the first suggested question; when it is answered, click the one that appears under the box | A query is written and kept; the second question is answered from memory in about a second | "Live: one agent's new question is worked out once. The next agent reuses it." |
| 9 | 1:46 | README, "Results" | Scroll to the table | The four rows | "Level with a plain agent on clean data. Ahead on badly named schemas." |
| 10 | 1:54 | README top | Nothing | `github.com/wrosko/shuttle` and the three commands | "One file, three commands, no key. Thank you." |

Without keys, replace beat 8 with tab A at `#/story/2?theme=light` (the same pair of asks,
recorded) and keep the narration.

## Notes for the take

- Say "note" and "second opinion", not "error detection". In this memory 3 of the 7 notes
  are false alarms and 3 wrong answers carry no note ([demo-memory.md](demo-memory.md)).
- Beat 6: the correction puts another agent's reading in place. Do not say it is now
  correct; the page says "a second reading, not ground truth".
- Beat 9: say "level". Do not say "more accurate" or "cheaper"; on clean data it was neither.
- Every number on screen in beats 1 to 7 is read from the memory file, and
  `uv run shuttle demo run` prints the same ones.
- `?theme=light`, `?names=1` (Relate labels on the cards) and `?query=1` (the Cypher panel
  open) go after the hash route, for example `#/tour/2?theme=light&query=1`.
- Beat 8: choosing the second suggestion switches "Asking as" to the other agent. If you
  type the question instead, click that agent first.
- The older seven-step story (two writers agree, reuse, why, rename, no guessing, teaching)
  is under "Step by step" at `#/story/1` to `#/story/7`. It replays a separate ten-step
  recording.
