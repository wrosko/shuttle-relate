# MCP server

`shuttle mcp` serves one graph and one ledger to an AI agent over MCP (stdio). The agent asks
plain-language questions; shuttle answers from stored query templates or a freshly written
query, and says how much to trust each answer. Every result is a JSON object; every error is
one line.

```
shuttle mcp --store GRAPH.rl --ledger LEDGER.rl [--graph NAME]
```

## Tools

| Tool | Arguments | Returns | Use it when |
| --- | --- | --- | --- |
| `ask` | `question` | `answered` (rows, `reading`, `trust`, `path`, `reused`, `query`, `params`, `answer_id`), `ambiguous` (`candidates`) or `refused` (`reason`, `detail`, `missing`) | You have a question about the data. Check that `reading` is what you meant; treat `trust: low` as unconfirmed. |
| `resolve` | `answer_id`, `choice` ("1", "2" or "none"), `note` | The same object as `ask` | `ask` returned `ambiguous`: pick the candidate that matches your intent. |
| `explain` | `answer_id` | Question, status, path, trust, reading, query, template, and every decision in order | An answer looks wrong, or you need a decision id. |
| `correct` | `decision_id`, `choice`, `note` | New decision id, affected answer ids, and each recompiled answer | A decision from `explain` was wrong. Nothing is deleted; answers resting on it are recomputed. |
| `schema` | none | Graph name, schema text, labels, relationship types | You need to know what the graph holds. |
| `templates` | `element` (optional) | Stored templates, or, with a label, relationship type or `Owner.property`, the templates and answers that depend on it | You want the stored queries, or what a rename would break. |

## Claude Code

```
claude mcp add shuttle -- uv run shuttle mcp --store data/graph.rl --ledger ledger.rl
```

Or in `.mcp.json` at the project root:

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/graph.rl", "--ledger", "ledger.rl"]
    }
  }
}
```

Keys go in the `.env` file (see `.env.example`), never in `.mcp.json`. shuttle finds `.env`
from any working directory. Replay mode needs no key:
`SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay`.

## Approval

Approval is automatic and evidence-based: two query writers agreeing, the caller's choice via
`resolve`, reuse, and contradictions (which demote a template). There is no human approval
step. A person may inspect or override with the CLI (`shuttle explain`, `shuttle correct`,
`shuttle templates approve`).
