"""Portable dump and load for Relate graphs (`shuttle store dump` and `shuttle store load`).

A dump is one gzipped JSON-lines file, readable without Relate:

    {"format": "relate-graph-dump", "version": 1, "name": ..., "nodes": N, "rels": M, ...}   header
    {"n": 17, "l": ["Person"], "p": {...}}                                                   one per node
    {"r": [17, "ACTED_IN", 42], "p": {...}}                                                  one per relationship
    {"ddl": "CREATE VECTOR INDEX ..."}                                                       one per index/constraint

Values JSON cannot hold are tagged: {"$date": ...}, {"$datetime": ...}, {"$time": ...},
{"$duration": ...}, {"$point": {...}}, {"$vector": [...], "dtype": ...}, {"$bytes": hex}.
An unknown value type raises: nothing is dropped silently.

No model calls. Pure functions plus two I/O entry points (`dump_store`, `load_dump`).
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import json
import math
import pathlib
import shutil
from collections import Counter
from collections.abc import Iterable, Iterator

import relate

from shuttle.errors import ShuttleError

FORMAT = "relate-graph-dump"
VERSION = 1
BATCH = 5000


class DumpError(ShuttleError):
    pass


# ---------- value encoding (pure) ----------


def encode(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            return {"$float": repr(v)}
        return v
    if isinstance(v, datetime.datetime):
        return {"$datetime": v.isoformat()}
    if isinstance(v, datetime.date):
        return {"$date": v.isoformat()}
    if isinstance(v, datetime.time):
        return {"$time": v.isoformat()}
    if isinstance(v, datetime.timedelta):
        return {"$duration": v.total_seconds()}
    if isinstance(v, (bytes, bytearray)):
        return {"$bytes": bytes(v).hex()}
    if isinstance(v, (list, tuple)):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {"$map": {k: encode(x) for k, x in v.items()}}
    name = type(v).__name__
    if name == "Point":
        p = {"srid": v.srid, "x": v.x, "y": v.y}
        if getattr(v, "z", None) is not None:
            p["z"] = v.z
        return {"$point": p}
    if name == "Vector":
        return {"$vector": [float(x) for x in v.values], "dtype": str(v.coordinate_type)}
    raise DumpError(f"cannot encode value of type {type(v).__module__}.{name}: {v!r}")


def decode(v):
    """Inverse of encode, except points and vectors, which stay tagged (see `_split_special`)."""
    if isinstance(v, list):
        return [decode(x) for x in v]
    if not isinstance(v, dict):
        return v
    if "$datetime" in v:
        return datetime.datetime.fromisoformat(v["$datetime"])
    if "$date" in v:
        return datetime.date.fromisoformat(v["$date"])
    if "$time" in v:
        return datetime.time.fromisoformat(v["$time"])
    if "$duration" in v:
        return datetime.timedelta(seconds=v["$duration"])
    if "$bytes" in v:
        return bytes.fromhex(v["$bytes"])
    if "$float" in v:
        return float(v["$float"])
    if "$map" in v:
        return {k: decode(x) for k, x in v["$map"].items()}
    if "$point" in v or "$vector" in v:
        return v
    raise DumpError(f"unknown tagged value: {sorted(v)}")


def _special(v) -> str | None:
    if isinstance(v, dict):
        return "point" if "$point" in v else "vector" if "$vector" in v else None
    return None


def _split_special(props: dict) -> tuple[dict, dict, dict]:
    """(plain, points, vectors): points and vectors are rebuilt by Cypher functions on load."""
    plain, points, vectors = {}, {}, {}
    for k, v in props.items():
        d = decode(v)
        s = _special(d)
        if s == "point":
            points[k] = d["$point"]
        elif s == "vector":
            vectors[k] = d
        elif isinstance(d, list) and any(_special(x) for x in d):
            raise DumpError(f"lists of points or vectors are not supported (property {k!r})")
        else:
            plain[k] = d
    return plain, points, vectors


def _q(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


# ---------- reading a store ----------


def iter_records(c) -> Iterator[dict]:
    """Yield node, relationship and ddl records from an open connection."""
    for row in c.execute("MATCH (n) RETURN id(n) AS i, labels(n) AS l, properties(n) AS p").data():
        yield {
            "n": row["i"],
            "l": sorted(row["l"]),
            "p": {k: encode(v) for k, v in sorted(row["p"].items())},
        }
    q = "MATCH (a)-[r]->(b) RETURN id(a) AS a, type(r) AS t, id(b) AS b, properties(r) AS p"
    for row in c.execute(q).data():
        yield {
            "r": [row["a"], row["t"], row["b"]],
            "p": {k: encode(v) for k, v in sorted(row["p"].items())},
        }
    for stmt in schema_statements(c):
        yield {"ddl": stmt}


def schema_statements(c) -> list[str]:
    """CREATE statements for user indexes and constraints (lookup indexes are built in)."""
    out = []
    cons = c.execute(
        "SHOW CONSTRAINTS YIELD name, createStatement RETURN name, createStatement"
    ).data()
    for r in cons:
        out.append(r["createStatement"])
    q = "SHOW INDEXES YIELD name, type, owningConstraint, createStatement RETURN name, type, owningConstraint, createStatement"
    for r in c.execute(q).data():
        if r["type"] == "LOOKUP" or r["owningConstraint"]:
            continue
        out.append(r["createStatement"])
    return sorted(out)


def fingerprint(records: Iterable[dict]) -> dict:
    """Id-independent content summary: equal fingerprints mean the same graph up to node ids.

    A node's key is the hash of its labels and properties; a relationship's key adds the keys of
    its two endpoints. Order does not matter.
    """
    node_key: dict[int, str] = {}
    labels, types = Counter(), Counter()
    acc_n = acc_r = 0
    n = r = 0
    ddl = []
    for rec in records:
        if "n" in rec:
            k = hashlib.sha256(
                json.dumps([rec["l"], rec["p"]], sort_keys=True).encode()
            ).hexdigest()
            node_key[rec["n"]] = k
            acc_n = (acc_n + int(k[:16], 16)) % (1 << 64)
            labels[":".join(rec["l"])] += 1
            n += 1
        elif "r" in rec:
            a, t, b = rec["r"]
            k = hashlib.sha256(
                json.dumps([node_key[a], t, node_key[b], rec["p"]], sort_keys=True).encode()
            ).hexdigest()
            acc_r = (acc_r + int(k[:16], 16)) % (1 << 64)
            types[t] += 1
            r += 1
        elif "ddl" in rec:
            ddl.append(rec["ddl"])
    return {
        "nodes": n,
        "rels": r,
        "labels": dict(sorted(labels.items())),
        "types": dict(sorted(types.items())),
        "node_hash": f"{acc_n:016x}",
        "rel_hash": f"{acc_r:016x}",
        "ddl": sorted(ddl),
    }


# ---------- dump ----------


def dump_store(
    store: pathlib.Path, out: pathlib.Path, name: str | None = None, dry_run: bool = False
) -> dict:
    """Write `store` (.rl) to `out` (.jsonl.gz). Returns the header. Dry run reads but writes nothing."""
    c = relate.connect(database=str(store), read_only=True)
    try:
        records = list(iter_records(c))
    finally:
        c.close()
    header = {
        "format": FORMAT,
        "version": VERSION,
        "name": name or store.stem,
        "relate": relate.__version__,
    }
    header.update(fingerprint(records))
    if dry_run:
        return header
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    # mtime=0 and an empty filename keep the file byte-identical across runs and paths.
    with open(tmp, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write((json.dumps(header, sort_keys=True) + "\n").encode())
        for rec in records:
            gz.write((json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    tmp.replace(out)
    return header


def read_dump(path: pathlib.Path) -> tuple[dict, list[dict]]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        header = json.loads(f.readline())
        if header.get("format") != FORMAT:
            raise DumpError(f"{path}: not a {FORMAT} file")
        if header.get("version") != VERSION:
            raise DumpError(
                f"{path}: dump version {header.get('version')} is not supported (expected {VERSION})"
            )
        return header, [json.loads(line) for line in f if line.strip()]


# ---------- load ----------


def _batches(rows: list, n: int = BATCH) -> Iterator[list]:
    for i in range(0, len(rows), n):
        yield rows[i : i + n]


def _set_special(c, match: str, rows: list[dict], kind: str) -> None:
    """rows: {"i": id, "k": property, ...}. Property names cannot be parameters, so group by name."""
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["k"], []).append(r)
    for k, rs in by_key.items():
        if kind == "point":
            expr = "point(r.v)"
            groups = {"": rs}
        else:
            groups = {}
            for r in rs:
                groups.setdefault(r["dtype"], []).append(r)
        for dtype, grp in groups.items():
            if kind == "vector":
                dim = len(grp[0]["v"])
                if any(len(r["v"]) != dim for r in grp):
                    raise DumpError(f"vector property {k!r} has mixed dimensions")
                if not dtype.replace("_", "").isalnum():
                    raise DumpError(f"bad vector dtype {dtype!r}")
                expr = f"vector(r.v, {dim}, {dtype.upper()})"
            for b in _batches(grp):
                c.execute(f"UNWIND $rows AS r {match} SET x.{_q(k)} = {expr}", {"rows": b})


def load_records(c, records: list[dict]) -> None:
    """Create every node, relationship and index from dump records on an open, empty connection."""
    new_id: dict[int, int] = {}
    by_labels: dict[tuple, list[dict]] = {}
    for rec in records:
        if "n" in rec:
            by_labels.setdefault(tuple(rec["l"]), []).append(rec)
    for labels, recs in by_labels.items():
        lab = "".join(":" + _q(x) for x in labels)
        points, vectors = [], []
        for b in _batches(recs):
            rows = []
            for rec in b:
                plain, pts, vecs = _split_special(rec["p"])
                rows.append({"p": plain})
                points.append(pts)
                vectors.append(vecs)
            got = c.execute(
                f"UNWIND $rows AS r CREATE (n{lab}) SET n = r.p RETURN id(n) AS i", {"rows": rows}
            ).data()
            if len(got) != len(b):
                raise DumpError(f"created {len(got)} nodes for a batch of {len(b)}")
            for rec, g in zip(b, got, strict=True):
                new_id[rec["n"]] = g["i"]
        m = "MATCH (x) WHERE id(x) = r.i"
        _set_special(
            c,
            m,
            [
                {"i": new_id[rec["n"]], "k": k, "v": v}
                for rec, p in zip(recs, points, strict=True)
                for k, v in p.items()
            ],
            "point",
        )
        _set_special(
            c,
            m,
            [
                {
                    "i": new_id[rec["n"]],
                    "k": k,
                    "v": v["$vector"],
                    "dtype": v.get("dtype", "FLOAT32"),
                }
                for rec, p in zip(recs, vectors, strict=True)
                for k, v in p.items()
            ],
            "vector",
        )
    by_type: dict[str, list[dict]] = {}
    for rec in records:
        if "r" in rec:
            a, t, b = rec["r"]
            if a not in new_id or b not in new_id:
                raise DumpError(f"relationship {rec['r']} names a node that is not in the dump")
            plain, pts, vecs = _split_special(rec["p"])
            if pts or vecs:
                raise DumpError("point or vector properties on relationships are not supported")
            by_type.setdefault(t, []).append({"a": new_id[a], "b": new_id[b], "p": plain})
    for t, rows in by_type.items():
        q = f"UNWIND $rows AS r MATCH (a) WHERE id(a) = r.a MATCH (b) WHERE id(b) = r.b CREATE (a)-[x:{_q(t)}]->(b) SET x = r.p"
        for b in _batches(rows):
            c.execute(q, {"rows": b})
    for rec in records:
        if "ddl" in rec:
            stmt = rec["ddl"]
            # A dump is data: only schema statements are accepted from it.
            if not stmt.lstrip().upper().startswith("CREATE ") or ";" in stmt.rstrip().rstrip(";"):
                raise DumpError(f"refusing non-schema statement from dump: {stmt[:80]!r}")
            kind = c.classify(stmt).query_type
            if kind != "s":
                raise DumpError(f"refusing statement classified as {kind!r}: {stmt[:80]!r}")
            c.execute(stmt)


def _remove(p: pathlib.Path) -> None:
    """Remove a store file (or a directory store) and nothing else."""
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def load_dump(
    path: pathlib.Path, store: pathlib.Path | None, force: bool = False, dry_run: bool = False
) -> dict:
    """Load a dump into a new store (`store=None` loads in memory and discards it, to verify the file).

    Returns {"header": ..., "loaded": fingerprint of what was loaded, "ok": bool}. An existing
    store is replaced only with `force`. Dry run parses and fingerprints the file, writing nothing.
    """
    header, records = read_dump(path)
    expected = {k: header[k] for k in ("nodes", "rels", "node_hash", "rel_hash")}
    if dry_run:
        fp = fingerprint(records)
        return {"header": header, "loaded": fp, "ok": all(fp[k] == v for k, v in expected.items())}
    if store is not None:
        if store.exists() and not force:
            raise DumpError(f"{store} exists; pass --force to replace it")
        store.parent.mkdir(parents=True, exist_ok=True)
        if store.suffix != ".rl":
            raise DumpError(f"{store}: a Relate store file must end in .rl")
        # Relate treats any path not ending in .rl as a directory store, so the temp name ends in .rl too.
        tmp = store.with_name(f".{store.stem}.loading.rl")
        _remove(tmp)
        target = str(tmp)
    else:
        target = ":memory:"
    c = relate.connect(database=target)
    try:
        load_records(c, records)
        c.commit()
        fp = fingerprint(iter_records(c))
    finally:
        c.close()
    ok = all(fp[k] == v for k, v in expected.items()) and fp["ddl"] == sorted(header.get("ddl", []))
    if store is not None:
        if not ok:
            _remove(tmp)
            raise DumpError(
                f"{path}: loaded graph does not match the dump header; {store} left untouched"
            )
        if not tmp.is_file():
            raise DumpError(f"{tmp}: Relate did not write a single store file")
        _remove(store)
        tmp.replace(store)
    return {"header": header, "loaded": fp, "ok": ok}
