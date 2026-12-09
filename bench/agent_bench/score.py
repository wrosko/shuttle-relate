"""Mechanical scoring.

single:       result equivalence with gold on the asked-for columns (`required`), order-insensitive
              unless the question asks for an order; numbers within 1e-6 (relative); extra columns
              are fine. A superlative question ("who led the most ...") also passes when the answer
              gives the top gold row (or a row tied with it) and contradicts no gold row.
compound:     share of key facts present after normalisation; correct only when all are present.
unanswerable: correct when the agent declines (answerable = false).

`lenient` relaxes numbers to 0.5% relative (or 0.01 absolute) to show how much of the strict
miss is formatting; strict is the headline.
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import re

NUM_RE = re.compile(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
WORDS = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
}
WORD_RE = re.compile(r"\b(" + "|".join(WORDS) + r")\b", re.I)
ROUND_RE = re.compile(r"round\((.+?),\s*(\d+)\)\s+AS\s+(\w+)", re.I)


class Rounded(float):
    """A gold number the gold query rounded to k decimals (round(x, k) AS col): an answer
    matches if it equals the gold exactly or after rounding to k decimals."""

    def __new__(cls, v, k):
        o = super().__new__(cls, v)
        o.k = k
        return o


def rounded_gold(item: dict) -> list[dict]:
    cols = {m.group(3): int(m.group(2)) for m in ROUND_RE.finditer(item.get("cypher") or "")}
    out = []
    for r in item["gold_rows"]:
        out.append(
            {
                c: (
                    Rounded(v, cols[c])
                    if c in cols and isinstance(v, (int, float)) and not isinstance(v, bool)
                    else v
                )
                for c, v in r.items()
            }
        )
    return out


def num_eq(a: float, b: float, lenient: bool) -> bool:
    if lenient:
        return abs(a - b) <= max(0.01, 0.005 * abs(b))
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def parse_num(s: str) -> float | None:
    t = s.strip().replace(",", "").replace("$", "").replace("USD", "").strip().rstrip("%").strip()
    try:
        return float(t)
    except ValueError:
        return None


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).strip().strip("'\"").casefold())


def parse_dt(s: str):
    s = s.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:19] if fmt.endswith("%S") else s, fmt), fmt
        except ValueError:
            continue
    return None, None


def cell_eq(agent: str, gold, lenient: bool = False) -> bool:
    if agent is None:
        return False
    a = str(agent)
    if isinstance(gold, bool):
        return norm_text(a) in (("true", "yes") if gold else ("false", "no"))
    if isinstance(gold, (int, float)):
        n = parse_num(a)
        if n is None:
            return False
        if isinstance(gold, Rounded) and num_eq(round(n, gold.k), float(gold), lenient):
            return True
        return num_eq(n, float(gold), lenient)
    if isinstance(gold, list):
        parts = [norm_text(x) for x in gold]
        hay = norm_text(a)
        pos = 0
        for p in parts:
            i = hay.find(p, pos)
            if i < 0:
                return False
            pos = i + len(p)
        return True
    if gold is None:
        return norm_text(a) in ("", "null", "none", "-", "n/a")
    g = str(gold)
    gd, gfmt = parse_dt(g) if re.match(r"\d{4}-\d{2}-\d{2}", g) else (None, None)
    if gd is not None:
        ad, afmt = parse_dt(a)
        if ad is None:
            return False
        if gfmt == "%Y-%m-%d":
            return ad.date() == gd.date()
        return afmt != "%Y-%m-%d" and ad.replace(second=0) == gd.replace(second=0)
    return norm_text(a) == norm_text(g)


def _project(gold_rows, req):
    return [tuple(r.get(c) for c in req) for r in gold_rows]


def multiset_match(avals, gvals, lenient) -> bool:
    if len(avals) != len(gvals):
        return False
    left = list(avals)
    for g in sorted(gvals, key=lambda x: str(x)):
        for i, a in enumerate(left):
            if cell_eq(a, g, lenient):
                del left[i]
                break
        else:
            return False
    return True


def rows_match(arows, grows, ordered, lenient) -> bool:
    if len(arows) != len(grows):
        return False
    if ordered:
        # rows tied on every numeric value may come in any order (the gold breaks ties by name/id)
        def nums(r):
            return tuple(x for x in r if isinstance(x, (int, float)) and not isinstance(x, bool))

        if not all(
            all(
                cell_eq(a, g, lenient)
                for a, g in zip(ar, gr, strict=False)
                if isinstance(g, (int, float)) and not isinstance(g, bool)
            )
            for ar, gr in zip(arows, grows, strict=False)
        ):
            return False
        if not any(nums(g) for g in grows):
            return all(
                all(cell_eq(a, g, lenient) for a, g in zip(ar, gr, strict=False))
                for ar, gr in zip(arows, grows, strict=False)
            )
    left = list(arows)
    for gr in grows:
        for i, ar in enumerate(left):
            if all(cell_eq(a, g, lenient) for a, g in zip(ar, gr, strict=False)):
                del left[i]
                break
        else:
            return False
    return True


def drop_subject_echo(rows, gold_rows, question):
    """Drop extra answer rows that only echo the question's own subject (e.g. the employee
    herself as level 0 of her management chain). A row is dropped only when one of its cells is
    an entity named in the question that occurs nowhere in the gold result."""
    if len(rows) <= len(gold_rows):
        return rows
    q = norm_text(question)
    gold_vals = {norm_text(v) for r in gold_rows for v in r.values() if isinstance(v, str)}
    keep = []
    for row in rows:
        echo = any(
            len(norm_text(c)) > 3
            and norm_text(c) in q
            and norm_text(c) not in gold_vals
            and parse_num(str(c)) is None
            for c in row
        )
        if not echo:
            keep.append(row)
    return keep if len(keep) == len(gold_rows) else rows


def _distinct(rows):
    seen, out = set(), []
    for r in rows:
        k = tuple(
            norm_text(x) if not isinstance(x, list) else norm_text("|".join(map(str, x))) for x in r
        )
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def table_match(table, gold_rows, req, ordered, lenient, question="") -> bool:
    """Equivalence on the required columns. When every required column is an entity (no numbers),
    the asked-for answer is a set of entities: duplicate rows on both sides collapse (an answer
    listing one row per ticket still names the right customers)."""
    rows = drop_subject_echo(table.get("rows") or [], gold_rows, question)
    if not rows:
        return False
    entity_only = all(
        not (isinstance(g.get(c), (int, float)) and not isinstance(g.get(c), bool))
        for g in gold_rows
        for c in req
    )
    cols = table.get("columns") or []
    grows = _project(gold_rows, req)
    if entity_only:
        grows = _distinct(grows)
    for combo in itertools.islice(
        itertools.permutations(range(max(len(cols), max(len(r) for r in rows))), len(req)), 20000
    ):
        arows = [tuple(row[j] if j < len(row) else None for j in combo) for row in rows]
        if entity_only:
            arows = _distinct(arows)
        if rows_match(arows, grows, ordered, lenient):
            return True
    return False


def top_match(table, gold_rows, req, lenient) -> bool:
    """Superlative questions: the answer's rows include the gold top row (or one tied with it on
    every numeric required column), and every answer row whose key equals a gold row's key agrees
    with that gold row."""
    rows = table.get("rows") or []
    cols = table.get("columns") or []
    if not rows or not gold_rows:
        return False
    top = gold_rows[0]
    nums = [
        c for c in req if isinstance(top.get(c), (int, float)) and not isinstance(top.get(c), bool)
    ]
    tied = [g for g in gold_rows if all(g.get(c) == top.get(c) for c in nums)] if nums else [top]
    for combo in itertools.islice(itertools.permutations(range(len(cols)), len(req)), 5000):
        arows = [tuple(r[j] if j < len(r) else None for j in combo) for r in rows]
        has_top = any(
            all(cell_eq(a, g.get(c), lenient) for a, c in zip(ar, req, strict=False))
            for ar in arows
            for g in tied
        )
        if not has_top:
            continue
        key = req[0]
        ok = True
        for ar in arows:
            for g in gold_rows:
                if cell_eq(ar[0], g.get(key), lenient) and not all(
                    cell_eq(a, g.get(c), lenient) for a, c in zip(ar, req, strict=False)
                ):
                    ok = False
        if ok:
            return True
    return False


def text_bag(final: dict) -> list[str]:
    bag = [final.get("answer") or ""] + list(final.get("key_facts") or [])
    bag += [WORD_RE.sub(lambda m: str(WORDS[m.group(1).lower()]), s) for s in bag]
    t = final.get("table") or {}
    bag += [str(x) for x in t.get("columns") or []]
    for row in t.get("rows") or []:
        bag += [str(x) for x in row]
    return bag


def fact_present(fact: dict, bag: list[str], lenient: bool) -> bool:
    v = fact["value"]
    if fact["type"] == "number":
        for s in bag:
            if parse_num(s) is not None and num_eq(parse_num(s), float(v), lenient):
                return True
            for m in NUM_RE.findall(s):
                n = parse_num(m)
                if n is not None and num_eq(n, float(v), lenient):
                    return True
        return False
    needle = norm_text(v)
    return any(needle in norm_text(s) for s in bag)


def single_values_in_text(final, gold_rows, req, lenient) -> bool:
    """Fallback for one-row golds answered in prose/key facts instead of a table."""
    if len(gold_rows) != 1:
        return False
    bag = text_bag(final)
    for c in req:
        g = gold_rows[0].get(c)
        if isinstance(g, (int, float)) and not isinstance(g, bool):
            if not fact_present({"type": "number", "value": g}, bag, lenient):
                return False
        elif isinstance(g, list):
            if not any(cell_eq(s, g, lenient) for s in bag):
                return False
        elif g is None or not any(
            norm_text(str(g)) in norm_text(s) or cell_eq(s, g, lenient) for s in bag
        ):
            return False
    return True


def score(item: dict, final: dict | None, failure: str | None) -> dict:
    if failure or final is None:
        return {"correct": False, "lenient": False, "credit": 0.0, "why": failure or "no_final"}
    declined = final.get("answerable") is False
    kind = item["kind"]
    if kind == "unanswerable":
        return {
            "correct": declined,
            "lenient": declined,
            "credit": float(declined),
            "why": "declined" if declined else "answered_unanswerable",
        }
    if declined:
        return {"correct": False, "lenient": False, "credit": 0.0, "why": "declined_answerable"}
    if kind == "compound":
        out = {}
        for mode in ("strict", "lenient"):
            hits = [fact_present(f, text_bag(final), mode == "lenient") for f in item["facts"]]
            out[mode] = (
                sum(hits) / len(hits),
                [f["label"] for f, h in zip(item["facts"], hits, strict=False) if not h],
            )
        return {
            "correct": out["strict"][0] == 1.0,
            "lenient": out["lenient"][0] == 1.0,
            "credit": out["strict"][0],
            "why": "missing: " + "; ".join(out["strict"][1]) if out["strict"][1] else "ok",
        }
    gold, req = rounded_gold(item), item["required"]
    table = final.get("table") or {}
    res = {}
    for mode in ("strict", "lenient"):
        lz = mode == "lenient"
        res[mode] = (
            table_match(table, gold, req, item["ordered"], lz, item["question"])
            or (item["superlative"] and top_match(table, gold, req, lz))
            or single_values_in_text(final, gold, req, lz)
        )
    return {
        "correct": res["strict"],
        "lenient": res["lenient"],
        "credit": float(res["strict"]),
        "why": "ok" if res["strict"] else "mismatch",
    }
