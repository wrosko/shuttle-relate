"""The judge for free-text investigation answers.

Each rubric fact gets one strict yes/no question. A cheap deterministic check goes first: when
every string of the fact's gold value (names, amounts with decimals, ids; never a bare small
integer) occurs in the answer, key facts or table, the fact is marked present without a model
call. Everything else is put to `claude-haiku-5-5` with the stable instructions first and a
cache marker, the fact and the answer after it. A deterministic check only ever says "present":
a miss always goes to the model. Each judgment records which of the two produced it.

Judgments are written into the run record (`judgments`, and `stale_judgments` for the old
values of a stale-probe run). Reruns skip facts that already have a judgment.
"""

from __future__ import annotations

import csv
import json
import os
import random
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_bench import loop
from agent_bench.investigation import string_check
from agent_bench.prompts import JUDGE_SYSTEM

JUDGE_MODEL = loop.MODELS["haiku"]
JUDGE_MAX_TOKENS = 2048  # the model thinks before its one word; a small limit cuts the word off
JUDGE_TRIES = 3  # a reply with no verdict is asked again
HUMAN_VALUES = {
    "yes": True,
    "y": True,
    "1": True,
    "true": True,
    "no": False,
    "n": False,
    "0": False,
    "false": False,
}


def answer_text(final: dict | None) -> str:
    """The answer, its key facts and its table rows as one text (what the judge reads)."""
    if not final:
        return ""
    parts = [str(final.get("answer") or "")]
    parts += [str(x) for x in final.get("key_facts") or []]
    table = final.get("table") or {}
    cols = table.get("columns") or []
    if cols:
        parts.append(" | ".join(str(c) for c in cols))
    parts += [" | ".join(str(c) for c in row) for row in table.get("rows") or []]
    return "\n".join(p for p in parts if p)


def judge_request(fact: str, text: str) -> dict:
    """The model request for one fact. Stable instructions first, with the cache marker."""
    return {
        "model": JUDGE_MODEL,
        "max_tokens": JUDGE_MAX_TOKENS,
        "system": [{"type": "text", "text": JUDGE_SYSTEM, "cache_control": {"type": "ephemeral"}}],
        "messages": [
            {
                "role": "user",
                "content": f"FACT: {fact}\n\nANSWER:\n{text}\n\n"
                "Does the answer state this fact? Answer yes only if the specific value is "
                "present and matches. Reply with yes or no.",
            }
        ],
    }


def parse_verdict(response: dict) -> bool | None:
    for block in response.get("content") or []:
        if block.get("type") == "text":
            word = block["text"].strip().lower().lstrip("*\"' ")
            if word.startswith("yes"):
                return True
            if word.startswith("no"):
                return False
            said = re.findall(r"\b(yes|no)\b", word)  # a sentence that ends in its verdict
            if said:
                return said[-1] == "yes"
    return None


@dataclass
class Pending:
    record: dict
    key: str  # "judgments" or "stale_judgments"
    fact_id: str
    fact: str
    value: Any


def plan(records: list[dict]) -> tuple[list[Pending], list[Pending]]:
    """(resolved by the string check, needs the model) over every unjudged fact. A record
    with no answer text (a failed run) needs neither: see `judge_records`."""
    cheap, model = [], []
    for r in records:
        if "rubric" not in r:
            continue
        text = answer_text(r.get("final"))
        for key, facts in (
            ("judgments", r["rubric"]),
            ("stale_judgments", r.get("stale_rubric") or []),
        ):
            if r.get(key):  # a judgment the model gave no verdict for is asked again
                r[key] = [j for j in r[key] if j.get("present") is not None]
            have = {j["fact"] for j in r.get(key) or []}
            for f in facts:
                if f["id"] in have:
                    continue
                item = Pending(r, key, f["id"], f["fact"], f.get("gold_value"))
                if not text:
                    continue
                (cheap if string_check(item.value, text) else model).append(item)
    return cheap, model


def estimate_usd(model_items: list[Pending]) -> float:
    total = 0.0
    for p in model_items:
        tokens = (
            len(JUDGE_SYSTEM) + len(p.fact) + len(answer_text(p.record.get("final"))) + 120
        ) // 4
        total += loop.cost_of(JUDGE_MODEL, {"input_tokens": tokens, "output_tokens": 3})
    return total


def _add(p: Pending, present: bool | None, source: str, cost: float = 0.0) -> None:
    p.record.setdefault(p.key, []).append(
        {"fact": p.fact_id, "present": present, "source": source, "cost_usd": cost}
    )


def judge_records(records: list[dict], client: loop.Client, cap: float, log=print) -> dict:
    """Fill in missing judgments in place. Returns counts and spend."""
    cheap, model = plan(records)
    for p in cheap:
        _add(p, True, "string")
    for r in records:  # no answer: every fact is absent, no call needed
        if "rubric" in r and not answer_text(r.get("final")):
            for key, facts in (
                ("judgments", r["rubric"]),
                ("stale_judgments", r.get("stale_rubric") or []),
            ):
                have = {j["fact"] for j in r.get(key) or []}
                for f in facts:
                    if f["id"] not in have:
                        r.setdefault(key, []).append(
                            {
                                "fact": f["id"],
                                "present": False,
                                "source": "no_answer",
                                "cost_usd": 0.0,
                            }
                        )
    calls = 0
    spent = 0.0
    stopped = False
    for p in model:
        if spent >= cap:
            stopped = True
            break
        request = judge_request(p.fact, answer_text(p.record.get("final")))
        verdict, cost = None, 0.0
        try:
            for _ in range(JUDGE_TRIES):
                response = client.create(**request)
                cost += loop.cost_of(JUDGE_MODEL, response.get("usage") or {})
                calls += 1
                verdict = parse_verdict(response)
                if verdict is not None:
                    break
        except Exception as error:  # an API error: leave the fact unjudged, say so
            log(f"judge error on {p.record['id']} {p.fact_id}: {type(error).__name__}")
            spent += cost
            continue
        spent += cost
        _add(p, verdict, "model", cost)
    for r in records:
        summarize_judgments(r)
    return {"string": len(cheap), "model_calls": calls, "spent": spent, "stopped": stopped}


def summarize_judgments(r: dict) -> None:
    """facts_right / facts_total / correct from the judgments (None-judged facts count as not
    right, and `judged` says whether every fact has a judgment)."""
    if "rubric" not in r:
        return
    by = {j["fact"]: j for j in r.get("judgments") or []}
    r["facts_total"] = len(r["rubric"])
    r["facts_right"] = sum(1 for f in r["rubric"] if (by.get(f["id"]) or {}).get("present") is True)
    r["judged"] = all((by.get(f["id"]) or {}).get("present") is not None for f in r["rubric"])
    r["correct"] = r["facts_right"] == r["facts_total"] and r["facts_total"] > 0
    r["lenient"] = r["correct"]
    r["credit"] = r["facts_right"] / max(1, r["facts_total"])
    r["why"] = f"{r['facts_right']}/{r['facts_total']} facts"
    stale = {j["fact"]: j for j in r.get("stale_judgments") or []}
    if r.get("stale_rubric"):
        r["stale_repeated"] = [
            f["id"] for f in r["stale_rubric"] if (stale.get(f["id"]) or {}).get("present") is True
        ]


def write_records(path: Path, records: list[dict]) -> None:
    """Rewrite a run file atomically with the judged records."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------- hand check sample


def excerpt(fact_value: Any, text: str, width: int = 300) -> str:
    """The start of the answer text, or the window around the first gold string in it."""
    flat = " ".join(text.split())
    from agent_bench.investigation import leaves

    for x in leaves(fact_value):
        needle = str(x)
        pos = flat.casefold().find(needle.casefold()) if len(needle) >= 4 else -1
        if pos >= 0:
            lo = max(0, pos - width // 2)
            return flat[lo : lo + width]
    return flat[:width]


def sample_rows(records_by_file: dict[str, list[dict]], n: int, seed: int) -> list[dict]:
    """A seeded sample of judgments across the run files, half model-judged and half
    string-checked when both exist."""
    pool: dict[str, list[dict]] = {"model": [], "string": []}
    for name, records in records_by_file.items():
        for r in records:
            facts = {f["id"]: f for f in r.get("rubric") or []}
            text = answer_text(r.get("final"))
            for j in r.get("judgments") or []:
                f = facts.get(j["fact"])
                if f is None or j.get("present") is None or j["source"] not in pool:
                    continue
                pool[j["source"]].append(
                    {
                        "run": name,
                        "task": r["id"],
                        "fact_id": j["fact"],
                        "fact": f["fact"],
                        "answer_excerpt": excerpt(f.get("gold_value"), text),
                        "judgment": "yes" if j["present"] else "no",
                        "source": j["source"],
                        "human": "",
                    }
                )
    rng = random.Random(seed)
    for rows in pool.values():
        rows.sort(key=lambda x: (x["run"], x["task"], x["fact_id"]))
        rng.shuffle(rows)
    want_model = min(len(pool["model"]), (n + 1) // 2)
    want_string = min(len(pool["string"]), n - want_model)
    want_model = min(len(pool["model"]), n - want_string)
    picked = pool["model"][:want_model] + pool["string"][:want_string]
    rng.shuffle(picked)
    return picked


CSV_COLUMNS = ("run", "task", "fact_id", "fact", "answer_excerpt", "judgment", "source", "human")


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(rows)


def agreement(path: Path) -> dict:
    """Agreement between the judge and the `human` column (rows with it filled in)."""
    rows = list(csv.DictReader(path.open()))
    filled = [r for r in rows if r.get("human", "").strip().lower() in HUMAN_VALUES]
    out: dict[str, Any] = {"rows": len(rows), "human_filled": len(filled), "by_source": {}}
    if not filled:
        return out
    pairs = [(r["judgment"] == "yes", HUMAN_VALUES[r["human"].strip().lower()], r) for r in filled]
    agree = sum(1 for a, b, _ in pairs if a == b)
    out["agree"] = agree
    out["agreement"] = agree / len(pairs)
    for source in sorted({r["source"] for _, _, r in pairs}):
        sub = [(a, b) for a, b, r in pairs if r["source"] == source]
        out["by_source"][source] = {"n": len(sub), "agree": sum(1 for a, b in sub if a == b)}
    out["judge_yes_human_no"] = sum(1 for a, b, _ in pairs if a and not b)
    out["judge_no_human_yes"] = sum(1 for a, b, _ in pairs if not a and b)
    out["disagreements"] = [
        {
            "task": r["task"],
            "fact_id": r["fact_id"],
            "judgment": r["judgment"],
            "source": r["source"],
        }
        for a, b, r in pairs
        if a != b
    ]
    return out
