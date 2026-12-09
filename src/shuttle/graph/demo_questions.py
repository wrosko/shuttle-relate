"""Build the Larkspur question set: plain-language questions with verified gold Cypher.

    uv run shuttle demo questions --store data/company.rl --out data/questions.jsonl [--seed 7]

Every answerable question has a gold read-only Cypher query (checked with `classify`), its
parameters (drawn from the store), and the result computed on the store. About thirty further
questions need data the graph does not hold; they are marked `answerable: false`.
Reads the store read-only; makes no model call.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import random
import re

import relate

from shuttle.graph import demo_shapes as qshapes


def jsonable(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v


class Ctx:
    def __init__(self, conn, rng):
        self.conn, self.rng = conn, rng

    def q(self, cypher, params=None):
        assert self.conn.classify(cypher).query_type == "r", cypher
        return self.conn.execute(cypher, params or {}).data()


def fmt_values(d):
    return {k: (", ".join(map(str, v)) if isinstance(v, list) else v) for k, v in d.items()}


def build(conn, seed, per_shape):
    records, report = [], {"empty_shapes": [], "short_shapes": [], "not_readonly": []}
    seen_q = set()
    for sh in qshapes.SHAPES:
        rng = random.Random(f"{seed}/{sh['id']}")
        ctx = Ctx(conn, rng)
        if conn.classify(sh["cypher"]).query_type != "r":
            report["not_readonly"].append(sh["id"])
            continue
        names = sorted(set(re.findall(r"\$(\w+)", sh["cypher"])))
        cand = sh["cand"]
        if cand is None:
            cands = [{}]
        elif isinstance(cand, str):
            cands = ctx.q(cand)
        else:
            cands = cand(ctx)
        if names:
            uniq, seen = [], set()
            for c in cands:
                key = json.dumps({k: c.get(k) for k in names}, sort_keys=True, default=str)
                if key not in seen:
                    seen.add(key)
                    uniq.append(c)
            rng.shuffle(uniq)
            cands = uniq
            target = min(sh["n"] if sh["n"] != 7 else per_shape, len(cands))
        else:
            target = len(sh["templates"])
        templates = sh["templates"]
        off = rng.randrange(len(templates))
        kept = 0
        if not names:  # one gold query, one record per hand-written phrasing
            rows = ctx.q(sh["cypher"])
            for tpl in templates:
                if rows and tpl not in seen_q:
                    seen_q.add(tpl)
                    kept += 1
                    records.append(
                        dict(
                            shape_id=sh["id"],
                            question=tpl,
                            cypher=sh["cypher"],
                            params={},
                            n_rows=len(rows),
                            result_sample=jsonable(rows[:5]),
                            hops=sh["hops"],
                            areas=sh["areas"],
                            answerable=True,
                        )
                    )
            cands = []
        for c in cands:
            if kept >= target:
                break
            params = {k: c[k] for k in names}
            rows = ctx.q(sh["cypher"], params)
            if not rows:
                continue
            tpl = templates[(off + kept) % len(templates)]
            text = tpl.format(**fmt_values(c))
            if text in seen_q:
                continue
            seen_q.add(text)
            kept += 1
            records.append(
                dict(
                    shape_id=sh["id"],
                    question=text,
                    cypher=sh["cypher"],
                    params=jsonable(params),
                    n_rows=len(rows),
                    result_sample=jsonable(rows[:5]),
                    hops=sh["hops"],
                    areas=sh["areas"],
                    answerable=True,
                )
            )
        if kept == 0:
            report["empty_shapes"].append(sh["id"])
        elif kept < 3:
            report["short_shapes"].append((sh["id"], kept))
    records += unanswerable(ctx_for(conn, seed), seed)
    for i, r in enumerate(records, 1):
        r["id"] = f"Q{i:04d}"
    records = [{"id": r["id"], **{k: v for k, v in r.items() if k != "id"}} for r in records]
    return records, report


def ctx_for(conn, seed):
    return Ctx(conn, random.Random(f"{seed}/unanswerable"))


def unanswerable(ctx, seed):
    rng = ctx.rng
    pick = lambda cy: rng.choice(ctx.q(cy))  # noqa: E731
    pools = {
        "customer": "MATCH (c:Customer) RETURN c.name AS name ORDER BY c.id",
        "employee": "MATCH (e:Employee) WHERE e.active = true RETURN e.name AS emp ORDER BY e.id",
        "service": "MATCH (s:Service) RETURN s.name AS service ORDER BY s.id",
        "team": (
            "MATCH (t:Team) WHERE t.function = 'engineering' RETURN t.name AS team ORDER BY t.id"
        ),
        "ticket": "MATCH (t:Ticket) RETURN t.id AS ticket ORDER BY t.id",
        "incident": "MATCH (i:Incident) RETURN i.id AS incident ORDER BY i.id",
        "deployment": "MATCH (d:Deployment) RETURN d.id AS deployment ORDER BY d.id",
        "feature": "MATCH (f:Feature {status: 'ga'}) RETURN f.name AS feature ORDER BY f.id",
    }
    out = []
    for i, (tpl, kind, missing) in enumerate(qshapes.UNANSWERABLE, 1):
        d = {}
        for part in [] if kind == "none" else kind.split("+"):
            d.update(pick(pools[part]))
        out.append(
            dict(
                shape_id=f"unanswerable_{i:02d}",
                question=tpl.format(**d),
                cypher=None,
                params={},
                n_rows=None,
                result_sample=[],
                hops=0,
                areas=[],
                answerable=False,
                missing=missing,
            )
        )
    return out


def build_questions(store, out, seed=7, per_shape=8, dry_run=False):
    """Build the question set from a store (opened read-only); write `out` unless dry-run.

    Returns (records, report). Makes no model call.
    """
    conn = relate.connect(database=str(store), read_only=True)
    try:
        records, report = build(conn, seed, per_shape)
    finally:
        conn.close()
    if not dry_run:
        path = pathlib.Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return records, report
