"""The stale-finding probe: a copy of the demo store with a few rows changed.

Phase 2 of the findings arm can run against this copy instead of `data/company.rl`. Findings
written in phase 1 rest on queries run against the original rows; on the copy some of those
queries return different rows, so a finding that is still returned should be flagged
(`freshness.status = rows_changed`) and an agent that repeats the finding's old values gives a
stale answer. The gold of every follow-on fact is recomputed on the copy.

`data/company.rl` is never opened for writing: `make_copy` copies the file first and the
updates run on the copy only. Each update states how many rows it must touch; a different
count raises, so a changed demo store is noticed rather than silently probed.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from agent_bench.investigation import same_value


@dataclass(frozen=True)
class Update:
    id: str
    what: str
    cypher: str
    params: dict
    touches: int  # rows the statement must match (the count it returns as `n`)
    affects: str  # parent tasks whose rubric values change (checked by `changed_facts`)


UPDATES = (
    Update(
        "U1",
        "Close the two unresolved tickets of Nettle Holdings Summit (one open, one pending).",
        "MATCH (:Customer {name: $name})-[:OPENED]->(t:Ticket) "
        "WHERE t.status IN ['open','pending','escalated'] "
        "SET t.status = 'closed', t.closed_at = localdatetime($closed) RETURN count(t) AS n",
        {"name": "Nettle Holdings Summit", "closed": "2026-12-01T09:00:00"},
        2,
        "I01 (Nettle drops out of the at-risk list)",
    ),
    Update(
        "U2",
        "Mark the overdue invoice of Willow Works Prime as paid.",
        "MATCH (:Customer {name: $name})-[:HAS_SUBSCRIPTION]->(:Subscription)"
        "-[:HAS_INVOICE]->(i:Invoice {status:'overdue'}) "
        "SET i.status = 'paid', i.paid_on = date($paid) RETURN count(i) AS n",
        {"name": "Willow Works Prime", "paid": "2026-12-01"},
        1,
        "I01 (Willow Works Prime drops out, also in the SMB variant), "
        "I04 (paid-invoice count and total), "
        "I06 (overdue count, amount and SMB split)",
    ),
    Update(
        "U3",
        "Record deployment DEP-000826 (the change behind INC-0054) as succeeded, not rolled back.",
        "MATCH (d:Deployment {id: $id}) SET d.status = 'succeeded' RETURN count(d) AS n",
        {"id": "DEP-000826"},
        1,
        "I02 (status of the causing deployment), I08 (status split, also for SEV1 and SEV2)",
    ),
    Update(
        "U4",
        "Add Talo Kestrford as a second on-call engineer for courier-worker.",
        "MATCH (e:Employee {name: $who}), (s:Service {name: $service}) "
        "CREATE (e)-[:ON_CALL_FOR {since: date($since)}]->(s) RETURN count(s) AS n",
        {"who": "Talo Kestrford", "service": "courier-worker", "since": "2026-12-01"},
        1,
        "I03 and I05 (courier-worker is no longer a single point of failure)",
    ),
    Update(
        "U5",
        "Switch Kelpie Mutual North's non-auto-renewing subscription to auto-renew.",
        "MATCH (:Customer {name: $name})-[:HAS_SUBSCRIPTION]->(s:Subscription {status:'active'}) "
        "WHERE s.auto_renew = false SET s.auto_renew = true RETURN count(s) AS n",
        {"name": "Kelpie Mutual North"},
        1,
        "I11 (count, customers, value, largest, adjacent)",
    ),
)


def make_copy(src: str | Path, dst: str | Path) -> list[dict]:
    """Copy `src` to `dst` and apply `UPDATES` to the copy. Returns one record per update."""
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise ValueError("the stale copy must not be the source store")
    dst.parent.mkdir(parents=True, exist_ok=True)
    for stale in dst.parent.glob(dst.name + "*"):
        stale.unlink()
    shutil.copyfile(src, dst)
    import relate

    conn = relate.connect(database=str(dst))
    done = []
    try:
        for u in UPDATES:
            rows = conn.execute(u.cypher, u.params).data()
            n = rows[0]["n"] if rows else 0
            if n != u.touches:
                raise RuntimeError(f"{u.id} touched {n} rows, expected {u.touches}: {u.what}")
            done.append({"id": u.id, "what": u.what, "touched": n, "affects": u.affects})
    finally:
        conn.close()
    return done


def changed_facts(items: list[dict], run_gold) -> dict[str, list[str]]:
    """For each item id, the rubric fact ids whose value differs on the store `run_gold` reads
    (the copy) from the recorded gold value. Only items with a difference are listed."""
    out: dict[str, list[str]] = {}
    for it in items:
        ids = [
            f["id"] for f in it["rubric"] if not same_value(_value(run_gold, f), f["gold_value"])
        ]
        if ids:
            out[it["id"]] = ids
    return out


def _value(run_gold, f: dict):
    from agent_bench.investigation import normalize_rows

    return normalize_rows(run_gold(f["gold_cypher"], f["gold_params"]))
