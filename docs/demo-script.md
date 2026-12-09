# Two-minute video: beat by beat

One browser window, 1440 by 900, light theme, zoom 100%. Two explorers: a live one (real
model calls, empty memory) and the recorded replay (for the rename, which needs the recorded
schema change). Before recording:

```sh
uv sync && uv run shuttle demo setup
uv run shuttle ui --demo --live --port 8765 --no-open   # tab A: live, empty memory; needs keys
uv run shuttle ui --demo --port 8766 --no-open          # tab B: the recorded replay, no key
```

Open tab A at `http://127.0.0.1:8765/#/ask?theme=light` and tab B at
`http://127.0.0.1:8766/#/story/4?theme=light`. Do one throwaway take first (about $0.05; the
spend cap of $1.00 is on the page). Restart tab A's server before the real take so memory is
empty again. The throwaway take also warms the writers' prompt cache, so the real take's
first ask shows little or no one-off cache cost.

Without keys, record every beat in tab B: beats 2 to 4 become `#/story/1`, `#/story/2` and
`#/story/3`. The narration stays the same.

| # | Time | Tab, address and click | On screen | Say (20 words or fewer) |
| --- | --- | --- | --- | --- |
| 1 | 0:00 | A, `#/ask` | The ask box, "Asking as support-bot", four suggested questions, "Memory is empty" | "shuttle is the shared memory of how a company's agents query its data. Memory is empty." |
| 2 | 0:08 | A, click the first suggestion ("a first ask (as support-bot)") | Steps as they happen; then rows, time, cost, a stored query marked "New in memory" | "Support-bot asks something new. Two models each write a query, they agree, and shuttle keeps it." |
| 3 | 0:30 | A, click the suggestion now under the ask box ("another agent… (as finance-bot)") | Answer in about a second; bars: first ask (support-bot) against this ask (finance-bot); "Already in memory" | "Finance-bot asks something similar in other words. It comes from memory: what one agent worked out, every agent reuses." |
| 4 | 0:48 | A, scroll down, click "Why this answer?" | The path: question, answer, judgments, stored query, reason to trust, fields | "Every answer comes with the path to why: judgments, query, evidence and fields, all in one Relate graph." |
| 5 | 1:00 | A, click "Show the Cypher query behind this picture" | One Cypher statement | "That picture is one Cypher path query over the memory graph." |
| 6 | 1:10 | B, `#/story/4` | "Before renaming Employee.role, see what depends on it": field, stored query, past answers, multi-step questions | "Before changing a field, walk the graph backwards: every stored query and past answer that depends on it." |
| 7 | 1:24 | B, click "Now someone renames it" (`#/story/5`) | The field struck through, "renamed to", the stored query marked "Stopped" | "Then it changes. shuttle recognises the rename and stops the stale query. Nothing is deleted." |
| 8 | 1:36 | B, `#/story/7` | "An agent that can write the query teaches the memory": taught by finance-bot, reused by support-bot | "Over MCP the agent writes the query itself. shuttle checks it once, keeps it, and the next agent reuses it." |
| 9 | 1:48 | README, the Results table | The table | "A Haiku agent with shuttle: 90% of first asks right. Asked again, 57% from memory. Badly named schema: 63 to 77 of 100." |
| 10 | 1:56 | README top, the repository address | `github.com/wrosko/shuttle` and `uv run shuttle ui --demo` | "Clone it, one command, no key. Thank you." |

Notes for the take:

- Beat 3: choosing the suggestion switches "Asking as" to finance-bot. If you type
  the question instead, click finance-bot first.
- Beat 9's numbers are single runs on a synthetic company graph (n = 70, 70 and 100); the
  first is level with an agent writing its own queries (62 of 70). Do not say "more accurate".
- A first ask is slower and dearer than an agent writing its own query. Beat 3 is where the
  payoff shows; do not claim more than the numbers on screen.
- The page reads the finished memory store, so step 4 of the story counts 7 past answers
  where step 8 of `shuttle demo run` printed 5: the two answers recomputed in its step 9 and
  nothing else account for the difference. Costs and times are the same in both.
- `?theme=dark`, `?names=1` and `?query=1` can be added to any address to preset the theme,
  the Relate labels and an open Cypher panel.
- In the recorded story the teaching agent's query is scripted, and the page says so. To
  show teach mode live, use the three commands in [mcp.md](mcp.md) or an agent with the MCP
  server configured.
