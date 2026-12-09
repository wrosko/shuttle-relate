# MCP server

`shuttle mcp` serves one graph and one memory store to an AI agent over MCP (stdio). The agent
asks plain-language questions; shuttle answers from stored query templates or a freshly
written query, and says how much to trust each answer. Every result is a JSON object; every
error is one line.

```
uv run shuttle mcp --store GRAPH.rl --ledger MEMORY.rl [--graph NAME] [--sql [NAME=]PATH ...]
```

The server starts without keys. It then prints one line to stderr naming the missing
variables; the read-only tools (`schema`, `templates`, `explain`, `why`, `impact`, `drift`,
`plan`) work, and a tool call that needs a model returns a refusal naming the variable.

## Tools

| Tool | Arguments | Returns | Use it when |
| --- | --- | --- | --- |
| `ask` | `question` | `answered` (rows, `reading`, `trust`, `path`, `reused`, `query`, `params`, `answer_id`), `ambiguous` (`candidates`) or `refused` (`reason`, `detail`, `missing`) | You have a question about the data. Check that `reading` is what you meant. |
| `ask_compound` | `question`, `synthesize` (default false) | `plan_id`, `steps` (each answered like `ask`), `complete`, `trust`, `model_calls`, `cost_usd` | The question needs several lookups: a comparison, an "and" question, or a second lookup about what the first found. |
| `resolve` | `answer_id`, `choice` ("1", "2" or "none"), `note` | The same object as `ask` | `ask` returned `ambiguous`: pick the candidate that matches your intent. |
| `explain` | `answer_id` | Question, status, path, trust, reading, query, template, and every decision in order | An answer looks wrong, or you need a decision id. |
| `why` | `answer_id` | Decisions with corrections, template, evidence, schema elements used, plans, `replaces` / `replaced_by` | You need everything an answer rests on. |
| `correct` | `decision_id`, `choice`, `note` | New decision id, affected answer ids, and each recompiled answer | A decision from `explain` was wrong. Nothing is deleted; answers resting on it are recomputed. |
| `schema` | none | Graph name, schema text, labels, relationship types | You need to know what the graph holds. |
| `templates` | `element` (optional) | Stored templates, or, with a label, relationship type or `Owner.property`, the templates and answers that depend on it | You want the stored queries, or what a rename would break. |
| `impact` | `element` | `element`, `templates`, `answers`, `plans`, `detail` reached by renaming or removing it | You are about to change the graph, or want the full reach including plans. |
| `drift` | `apply` (default false) | `baseline`, `changed`, `added`, `removed`, `renames`, `demoted`, `snapshot_id` | The graph may have changed. The default is a dry run that writes nothing; `apply=true` stops affected templates being served and takes a new snapshot. |
| `plan` | `plan_id` (optional) | With an id: its `steps`. Without: the recorded plans (id, at, kind, method, status, question, step count) | You want to see how `ask_compound` split a question, or list past plans. |

## What trust means

- `high`: the caller chose the reading with `resolve`; or a person recorded an approval; or two
  writers agreed and the template was then reused 3 times, each passing the result check,
  without a contradiction.
- `medium`: two independent query writers returned the same rows. A schema change since the
  template was written caps trust here.
- `low`: nothing confirms it, or a contradiction, correction or schema change is newer than the
  confirmation, or a schema element it uses is gone. Treat it as unconfirmed and say so.

## Claude Code

From the repository root (`uv run shuttle demo setup` builds `data/company.rl`):

```
claude mcp add shuttle -- uv run shuttle mcp --store data/company.rl --ledger data/ledger.rl
```

Without keys, start from the demo's memory store instead, which already holds templates,
plans and evidence: run `uv run shuttle demo run --workdir data/demo-run` once and pass
`--ledger data/demo-run/memory.rl`. Questions the demo asked are then answered with no model
call.

Or in `.mcp.json` at the project root, with relative paths:

```json
{
  "mcpServers": {
    "shuttle": {
      "command": "uv",
      "args": ["run", "shuttle", "mcp", "--store", "data/company.rl", "--ledger", "data/ledger.rl"]
    }
  }
}
```

`data/ledger.rl` is created on first use and is git-ignored.

## Other MCP clients

Any client that starts a stdio server: command `uv`, args
`["run", "shuttle", "mcp", "--store", "data/company.rl", "--ledger", "data/ledger.rl"]`, working
directory the repository root, `env` optional (for example `SHUTTLE_DECIDE_BACKEND`).

Keys go in the `.env` file (see `.env.example`), never in `.mcp.json`. shuttle finds `.env`
from any working directory. Replay mode serves only judgments the memory store already holds
and needs no key: `SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay`.

## Approval

Approval is automatic and evidence-based: two query writers agreeing, the caller's choice via
`resolve`, reuse, and contradictions (which demote a template). There is no human approval
step. A person may inspect or override with the CLI (`shuttle explain`, `shuttle correct`,
`shuttle templates approve`).

## More than one store

Started with `--sql [NAME=]PATH` (repeatable), the server also answers over SQLite files,
read-only. `ask`, `ask_compound` and `schema` then accept an optional `target`: the name of
one store (`schema` lists them in `stores`). With `target` empty, `ask` asks one routing
decision and returns `store` with the outcome. When that decision says the question needs
several stores, `ask` tries each store's stored templates (most probable store first); if
none answers, it plans the question across the stores and returns `status: "planned"`,
`store: "several"` and the same fields as `ask_compound`. `ask_compound` plans across every
store and returns `joins` (the combined rows of a step fed by another step's result).
`impact` takes the same `target`. Without `--sql` every tool behaves as described above.
