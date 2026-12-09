"""Turn the NTSB aviation accident database (`avall.mdb`) into a Relate graph dump, keeping the
real column names.

    uv run --with access-parser==0.0.6 python scripts/ntsb_dump.py \
        --mdb raw/avall.mdb --year 2022 --out data/ntsb/ntsb-2022.jsonl.gz
    uv run shuttle store load data/ntsb/ntsb-2022.jsonl.gz --out stores/ntsb.rl

What it keeps, for the events of one year (`ev_year`):

    one node per row of `events`, `aircraft`, `engines`, `Findings`, `Events_Sequence` and
    `injury`, labelled with the table name; plus every row of the lookup tables `states` and
    `Country`. Properties are the table's own columns under their own names, values as typed
    by Access (text codes stay text: `far_part` "091" keeps its zeros). Empty text and NULL
    become a missing property; a column empty in every kept row is left out.

    one relationship per foreign key, named after the key column, from the referencing row to
    the referenced one: (aircraft)-[:EV_ID]->(events), (engines|Findings|Events_Sequence|
    injury)-[:AIRCRAFT_KEY]->(aircraft) (the key is ev_id + Aircraft_Key), (events)-[:EV_STATE]->
    (states), (events)-[:EV_COUNTRY]->(Country). The key columns stay as properties too.

What it drops: columns that name or locate people or a single aircraft (owner and operator
names and addresses, registration and serial numbers, coordinates and zip code of the site),
the record-keeping columns `lchg_date` and `lchg_userid`, and `metar` (raw weather text). The
tables `Flight_Crew`, `flight_time` and `narratives` (people and free text) are not read, nor
the data dictionary or the code tables: the dictionary is what drafted meanings are scored
against, so it stays out of the graph.

The .mdb is read with the pure-Python `access-parser` (not a shuttle dependency; `uv run
--with` adds it for one run). Values are data: nothing from the file is executed. No model
calls. The transform (`build_records`) is a pure function, tested on a tiny fixture.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import json
import pathlib
import re
import sys
from collections.abc import Iterable

GRAPH_TABLES = ("events", "aircraft", "engines", "Findings", "Events_Sequence", "injury")
LOOKUP_TABLES = ("states", "Country")

DROP = {
    "*": {"lchg_date", "lchg_userid"},
    "events": {
        "latitude",
        "longitude",
        "dec_latitude",
        "dec_longitude",
        "ev_site_zipcode",
        "metar",
    },
    "aircraft": {
        "regis_no",
        "acft_serial_no",
        "owner_acft",
        "owner_street",
        "owner_city",
        "owner_state",
        "owner_country",
        "owner_zip",
        "oper_individual_name",
        "oper_name",
        "oper_dba",
        "oper_street",
        "oper_city",
        "oper_state",
        "oper_country",
        "oper_zip",
        "oper_code",
        "oper_cert_num",
    },
}

# (child table, relationship type, parent table, [(child column, parent column)])
FOREIGN_KEYS = (
    ("aircraft", "EV_ID", "events", (("ev_id", "ev_id"),)),
    *(
        (t, "AIRCRAFT_KEY", "aircraft", (("ev_id", "ev_id"), ("Aircraft_Key", "Aircraft_Key")))
        for t in ("engines", "Findings", "Events_Sequence", "injury")
    ),
    ("events", "EV_STATE", "states", (("ev_state", "state"),)),
    ("events", "EV_COUNTRY", "Country", (("ev_country", "COUNTRY_CODE"),)),
)

MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2}) 00:00:00$")


def clean(value):
    """One cell, as typed by the reader: empty text -> None, a midnight timestamp -> a date
    tag, single-precision noise trimmed (30.190000534057617 -> 30.19)."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return float(f"{value:.7g}")
    if isinstance(value, datetime.datetime):
        return {"$date": value.date().isoformat()} if value.time() == datetime.time() else value
    if isinstance(value, str):
        if not value.strip():
            return None
        m = MIDNIGHT.match(value)
        return {"$date": m.group(1)} if m else value
    raise ValueError(f"unexpected cell type {type(value).__name__}")


def _keep_columns(table: str, rows: list[dict]) -> list[str]:
    drop = DROP["*"] | DROP.get(table, set())
    cols = list(rows[0]) if rows else []
    return [c for c in cols if c not in drop and any(r.get(c) is not None for r in rows)]


def build_records(tables: dict[str, list[dict]], year: int) -> list[dict]:
    """Dump records (`relate-graph-dump` v1, header excluded) for the events of `year`.

    `tables` maps a table name to its rows (column -> value, as the reader typed them)."""
    events = [r for r in tables["events"] if r.get("ev_year") == year]
    ids = {r["ev_id"] for r in events}
    kept: dict[str, list[dict]] = {"events": events}
    for t in GRAPH_TABLES[1:]:
        kept[t] = [r for r in tables.get(t, []) if r.get("ev_id") in ids]
    for t in LOOKUP_TABLES:
        kept[t] = list(tables.get(t, []))
    records: list[dict] = []
    index: dict[str, dict[tuple, int]] = {}
    next_id = 0
    for table in (*GRAPH_TABLES, *LOOKUP_TABLES):
        rows = [{k: clean(v) for k, v in r.items()} for r in kept[table]]
        cols = _keep_columns(table, rows)
        index[table] = {}
        for r in rows:
            props = {c: r[c] for c in cols if r.get(c) is not None}
            records.append({"n": next_id, "l": [table], "p": dict(sorted(props.items()))})
            for _, _, parent, pairs in FOREIGN_KEYS:
                if parent == table:
                    index[table][tuple(r.get(p) for _, p in pairs)] = next_id
            r["__id"] = next_id
            next_id += 1
        kept[table] = rows
    for child, rel, parent, pairs in FOREIGN_KEYS:
        for r in kept[child]:
            key = tuple(r.get(c) for c, _ in pairs)
            target = index[parent].get(key)
            if target is not None and None not in key:
                records.append({"r": [r["__id"], rel, target], "p": {}})
    return records


def write_dump(records: list[dict], out: pathlib.Path, name: str) -> dict:
    """Write records with a verified header, byte-identical across runs, as `store dump` does."""
    import relate

    from shuttle.graph.dumpio import FORMAT, VERSION, fingerprint

    header = {"format": FORMAT, "version": VERSION, "name": name, "relate": relate.__version__}
    header.update(fingerprint(records))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    with open(tmp, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write((json.dumps(header, sort_keys=True) + "\n").encode())
        for rec in records:
            gz.write((json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    tmp.replace(out)
    return header


def read_mdb(path: pathlib.Path, names: Iterable[str]) -> dict[str, list[dict]]:
    from access_parser import AccessParser  # only for this script: `uv run --with access-parser`

    db = AccessParser(str(path))
    tables = {}
    for name in names:
        cols = db.parse_table(name)
        n = len(next(iter(cols.values()))) if cols else 0
        tables[name] = [{c: v[i] for c, v in cols.items()} for i in range(n)]
    return tables


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mdb", required=True, help="avall.mdb from data.ntsb.gov/avdata (unzipped)")
    p.add_argument("--year", type=int, default=2022, help="keep the events of this ev_year")
    p.add_argument("--out", required=True, help="the dump to write (.jsonl.gz)")
    p.add_argument("--name", default="", help="graph name in the header (default: file stem)")
    p.add_argument("--dry-run", action="store_true", help="read and count; write nothing")
    args = p.parse_args(argv)
    tables = read_mdb(pathlib.Path(args.mdb), (*GRAPH_TABLES, *LOOKUP_TABLES))
    records = build_records(tables, args.year)
    nodes = sum(1 for r in records if "n" in r)
    print(f"{nodes} nodes, {len(records) - nodes} relationships for ev_year {args.year}")
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    out = pathlib.Path(args.out)
    header = write_dump(records, out, args.name or out.name.split(".")[0])
    print(f"wrote {out} ({out.stat().st_size} bytes): {header['labels']} {header['types']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
