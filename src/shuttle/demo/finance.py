"""The part of the fictional company that lives in SQL: a finance and usage slice that is NOT
in the graph and joins to it by customer id (and payments to graph invoices by invoice id).

    billing_accounts(customer_id, billing_country, payment_terms_days, credit_limit)
    payments(payment_id, invoice_id, customer_id, paid_on, amount, method)
    usage_daily(customer_id, day, api_calls, active_seats)
    nps_responses(response_id, customer_id, responded_on, score, channel)

Derived from the same seeded company (`shuttle.demo.builder`), so the same seed and scale
always give the same rows; nothing reads the clock. No SQL is written here: the tables are
specs and the rows are values handed to `shuttle.targets.sqlite.create_database`.
"""

from __future__ import annotations

import datetime as dt
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shuttle.demo import builder
from shuttle.errors import ShuttleError
from shuttle.targets.sqlite import TableSpec, create_database, table_digest

SQL_NAME = "finance.sqlite"
MANIFEST_NAME = "finance.manifest.json"
USAGE_DAYS = 45

TABLES = (
    TableSpec(
        "billing_accounts",
        (("customer_id", "TEXT"), ("billing_country", "TEXT"),
         ("payment_terms_days", "INTEGER"), ("credit_limit", "REAL")),
        ("customer_id",),
    ),
    TableSpec(
        "payments",
        (("payment_id", "TEXT"), ("invoice_id", "TEXT"), ("customer_id", "TEXT"),
         ("paid_on", "DATE"), ("amount", "REAL"), ("method", "TEXT")),
        ("payment_id",),
        (("customer_id", "billing_accounts", "customer_id"),),
    ),
    TableSpec(
        "usage_daily",
        (("customer_id", "TEXT"), ("day", "DATE"), ("api_calls", "INTEGER"),
         ("active_seats", "INTEGER")),
        ("customer_id", "day"),
        (("customer_id", "billing_accounts", "customer_id"),),
    ),
    TableSpec(
        "nps_responses",
        (("response_id", "TEXT"), ("customer_id", "TEXT"), ("responded_on", "DATE"),
         ("score", "INTEGER"), ("channel", "TEXT")),
        ("response_id",),
        (("customer_id", "billing_accounts", "customer_id"),),
    ),
)  # fmt: skip

COUNTRIES = {
    "NA": ["United States", "Canada"],
    "EMEA": ["Germany", "France", "Netherlands", "Ireland"],
    "APAC": ["Australia", "Singapore", "Japan"],
    "LATAM": ["Brazil", "Mexico"],
}
TERMS = {"Startup": [15, 30], "SMB": [30, 30, 45], "Mid-Market": [30, 45, 60], "Enterprise": [60]}
METHODS = {
    "Startup": (["card", "ach"], [85, 15]),
    "SMB": (["card", "ach", "wire"], [60, 30, 10]),
    "Mid-Market": (["ach", "wire", "card", "check"], [45, 35, 12, 8]),
    "Enterprise": (["wire", "ach", "check"], [65, 25, 10]),
}
CHANNELS = (["email", "in_app", "call"], [55, 35, 10])


def _rng(seed: int, scale: str, name: str) -> random.Random:
    return random.Random(f"{seed}/{scale}/finance/{name}")


def build_rows(seed: int = 7, scale: str = "small") -> dict[str, list[tuple[Any, ...]]]:
    """Every table's rows for (seed, scale), in primary-key order."""
    g = builder.build(seed, scale)
    customers = sorted(g.nodes["Customer"], key=lambda c: c["id"])
    asof = builder.ASOF
    rows: dict[str, list[tuple[Any, ...]]] = {t.name: [] for t in TABLES}

    r = _rng(seed, scale, "accounts")
    for cu in customers:
        limit = round(max(2500.0, cu["peak_arr"] * r.uniform(0.15, 0.35)), -2)
        rows["billing_accounts"].append(
            (cu["id"], r.choice(COUNTRIES[cu["region"]]), r.choice(TERMS[cu["segment"]]), limit)
        )

    r = _rng(seed, scale, "payments")
    paid = [i for i in g.nodes["Invoice"] if i["paid_on"] is not None]
    number = 0
    for inv in sorted(paid, key=lambda i: i["id"]):
        cu = inv["_sb"]["_cu"]
        methods, weights = METHODS[cu["segment"]]
        method = r.choices(methods, weights)[0]
        parts = [inv["amount"]]
        if inv["amount"] > 400 and r.random() < 0.08:  # paid in two instalments
            first = round(inv["amount"] * 0.6, 2)
            parts = [first, round(inv["amount"] - first, 2)]
        for k, amount in enumerate(parts):
            number += 1
            day = min(inv["paid_on"] + dt.timedelta(days=9 * k), asof - dt.timedelta(days=1))
            rows["payments"].append(
                (f"PAY-{number:06d}", inv["id"], cu["id"], day.isoformat(), amount, method)
            )

    r = _rng(seed, scale, "usage")
    for cu in customers:
        seats = sum(s["seats"] for s in cu["_subs"] if s["status"] in ("active", "trial"))
        per_seat = r.lognormvariate(3.6, 0.7)
        for back in range(USAGE_DAYS, 0, -1):
            day = asof - dt.timedelta(days=back)
            if cu["signed_on"] > day or (cu["churned_on"] and day >= cu["churned_on"]):
                continue
            active = max(1, int(seats * r.uniform(0.45, 0.95)))
            weekday = 0.25 if day.weekday() >= 5 else 1.0
            calls = int(active * per_seat * weekday * r.uniform(0.7, 1.3))
            rows["usage_daily"].append((cu["id"], day.isoformat(), calls, active))

    r = _rng(seed, scale, "nps")
    responses = []
    for cu in customers:
        start = max(cu["signed_on"] + dt.timedelta(days=30), dt.date(2025, 1, 1))
        end = (cu["churned_on"] or asof) - dt.timedelta(days=1)
        if start >= end:
            continue
        mood = r.gauss(5.2 if cu["status"] == "churned" else 7.8, 1.2)
        for _ in range(r.randrange(2, 7)):
            day = start + dt.timedelta(days=r.randrange((end - start).days))
            score = max(0, min(10, round(r.gauss(mood, 1.6))))
            responses.append((day.isoformat(), cu["id"], score, r.choices(*CHANNELS)[0]))
    for number, (day, customer, score, channel) in enumerate(sorted(responses), 1):
        rows["nps_responses"].append((f"NPS-{number:05d}", customer, day, score, channel))
    return rows


@dataclass(frozen=True)
class SqlResult:
    path: Path | None
    tables: dict[str, int]
    verified: bool | None = None  # against the manifest, when there is one
    size_bytes: int = 0


def generate_sql(
    out: Path, seed: int = 7, scale: str = "small", *, force: bool = False,
    dry_run: bool = False, manifest: Path | None = None,
) -> SqlResult:  # fmt: skip
    """Write the SQLite file for (seed, scale) to `out`. Dry run builds the rows only. With
    `manifest` (a committed `finance.manifest.json`) the written file is verified against it:
    row counts and a hash of every table."""
    if out.suffix != ".sqlite":
        raise ShuttleError(f"a SQLite demo file must end in .sqlite: {out}")
    rows = build_rows(seed, scale)
    counts = {name: len(table) for name, table in rows.items()}
    if dry_run:
        return SqlResult(None, counts)
    if out.exists():
        if not force:
            raise ShuttleError(f"{out} exists; pass --force to replace it")
        out.unlink()
    out.parent.mkdir(parents=True, exist_ok=True)
    create_database(out, TABLES, rows)
    verified = None
    if manifest is not None and manifest.is_file():
        expected = json.loads(manifest.read_text(encoding="utf-8"))
        verified = expected.get("tables") == table_digest(out)
        if not verified:
            raise ShuttleError(f"{out.name} does not match {manifest.name}: regenerate both")
    return SqlResult(out, counts, verified, out.stat().st_size)


def write_manifest(sqlite_file: Path, manifest: Path, seed: int, scale: str) -> None:
    """Record what a generated file must hold (row counts and table hashes)."""
    body = {
        "_note": "Synthetic. Written by `shuttle demo generate-sql --manifest`; verifies the "
        "SQLite file `shuttle demo setup` generates.",
        "seed": seed,
        "scale": scale,
        "tables": table_digest(sqlite_file),
    }
    manifest.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
