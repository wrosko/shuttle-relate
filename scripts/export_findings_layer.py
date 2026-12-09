"""Export the findings of a memory store as the demo's findings layer.

    uv run python scripts/export_findings_layer.py MEMORY.rl --ids ID,ID \
        --out data/demo/findings.json --model claude-haiku-5-5 \
        --command "the command that made MEMORY.rl"

The memory store must come from a real agent run (for the shipped layer: phase 1 and 2 of the
bench's findings arm, see bench/README.md). The file is never edited by hand. `shuttle ui
--demo` replays it onto a copy of the recorded memory; see `shuttle.demo.findings_layer`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from shuttle.demo import findings_layer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("memory", help="the memory store (.rl) of a real agent run")
    parser.add_argument("--ids", default="", help="finding ids (or starts of ids), comma-separated")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="", help="the agent model of the run")
    parser.add_argument("--command", default="", help="the command that made the run")
    args = parser.parse_args()
    ids = tuple(i.strip() for i in args.ids.split(",") if i.strip())
    about = {
        "exported": dt.date.today().isoformat(),
        "model": args.model,
        "command": args.command,
        "note": "Written by an agent in a recorded run; exported, not edited.",
    }
    layer = findings_layer.export(Path(args.memory), ids, about)
    Path(args.out).write_text(json.dumps(layer, indent=1, ensure_ascii=False) + "\n", "utf-8")
    print(
        f"{len(layer['investigations'])} findings and {len(layer['reruns'])} reruns -> {args.out}"
    )


if __name__ == "__main__":
    main()
