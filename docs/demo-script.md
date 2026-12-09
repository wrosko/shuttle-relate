# Two-minute demo: shot list

One browser window, 1440 by 900, light theme, zoom 100%. Two explorers run side by side: a
live one (real model calls, empty memory) and the offline replay (for the rename beat, which
needs the recorded schema change). Before recording:

```sh
uv sync && uv run shuttle demo setup
uv run shuttle ui --demo --live --port 8765 --no-open   # tab A: live, empty memory; needs keys
uv run shuttle ui --demo --port 8766 --no-open          # tab B: the recorded replay, no key
```

Open tab A at `http://127.0.0.1:8765/#/ask?theme=light` and tab B at
`http://127.0.0.1:8766/#/story/5?theme=light`. Do one throwaway take first: the live asks
cost about a cent in total and the spend cap ($1.00) is shown on the page. Restart tab A's
server before the real take so memory is empty again.

Without keys, record every beat in tab B instead: beats 2 and 3 become `#/story/1` and
`#/story/2`, and the narration stays the same.

| # | Time | Tab, address and click | On screen | Say (20 words or fewer) |
| --- | --- | --- | --- | --- |
| 1 | 0:00 | A, `#/ask` | The ask box, four suggested questions, "Memory holds 0 questions" | "shuttle is the shared memory of how a company's agents query its data. Memory is empty. Let's ask." |
| 2 | 0:10 | A, click the first suggestion (hint: "a first ask") | Steps appear as they happen: looking in memory, two models writing a query; then rows, time, cost, a stored query marked "New in memory" | "Nothing in memory fits, so two models each write a query. They agree, so shuttle keeps it." |
| 3 | 0:30 | A, click the second suggestion (hint: "the same kind of question") | Result in under a second; bars: first ask against this ask; "Already in memory" | "Another agent, other words, same kind of question. It comes from memory: faster and cheaper, with real numbers." |
| 4 | 0:45 | A, click the third suggestion (hint: "can be read two ways") | Two reading cards, each with "This is what I meant"; click one | "When a question could mean two things, shuttle does not guess. The choice is remembered for every agent." |
| 5 | 1:00 | A, `#/questions/2` | The path: question, answer, judgments, stored query, reason to trust, fields | "Every answer comes with the path to why: question, judgments, query, reason, fields. All nodes in one Relate graph." |
| 6 | 1:12 | A, same page, click "Show the Cypher query behind this picture" | One Cypher statement | "That picture is one Cypher path query over the memory graph." |
| 7 | 1:22 | B, `#/story/5` | "Before renaming Employee.role, see what depends on it": field, stored query, past answers, multi-step questions | "Before renaming a field, follow the graph backwards: every stored query and past answer that depends on it." |
| 8 | 1:36 | B, click "Now someone renames it" (`#/story/6`) | The field struck through, "renamed to", the stored query marked "Stopped", past answers kept | "Rename it anyway. shuttle recognises the rename and stops serving the stale query. Nothing is deleted." |
| 9 | 1:48 | B, `#/map`, then click "Relate names" | Nine kinds of node with counts and the relationships between them | "Everything shuttle remembers is this one graph, in a single Relate file." |
| 10 | 1:56 | Terminal: `uv run shuttle ui --demo` | The command | "Clone, one command, no key. What one agent works out, every agent can reuse." |

Notes for the take:

- The suggested questions on tab A come from `data/demo/script.json`; with `--store` on
  another graph they are built from that graph's schema, so read the hints, not the wording.
- A first ask is slower and dearer than an agent writing its own query. Beat 3 is where the
  payoff shows; do not claim more than the numbers on screen.
- `?theme=dark`, `?names=1` and `?query=1` can be added to any address to preset the theme,
  the Relate labels and an open Cypher panel.

## Optional extra beat: an agent teaches the memory (terminal, about 20 seconds)

The MCP server's default (`SHUTTLE_MISS=teach`) hands a miss back to the calling agent. The
recording above does not show it; the same three steps run in a terminal, with keys:

```sh
Q="Which services still list a departed engineer in the rotation?"
uv run shuttle ask "$Q" --store data/company.rl --ledger data/teach.rl --miss teach
uv run shuttle run "MATCH (e:Employee)-[:ON_CALL_FOR]->(s:Service) WHERE e.active = false RETURN s.name AS service, e.name AS engineer" \
  --question "$Q" --caller agent-a --store data/company.rl --ledger data/teach.rl
uv run shuttle remember ANSWER_ID --store data/company.rl --ledger data/teach.rl
uv run shuttle ask "$Q" --store data/company.rl --ledger data/teach.rl --miss teach
```

Say: "No stored query, so shuttle hands the agent the part of the schema it needs. The agent
writes the query, shuttle checks the result and keeps it. The next agent gets it from memory."
