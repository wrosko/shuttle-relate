"""Read a graph's schema from the store at runtime. No dataset-specific code.

Structure comes from Relate's `db.schema.*` procedures; counts and value profiles come from a
capped sample per label and relationship type. Label and type names are always passed as
parameters (`MATCH (x:$($label))`), never spliced into query text.
"""

from __future__ import annotations

import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

import relate

from shuttle.contracts import (
    NodeType,
    PropertyInfo,
    RelationshipType,
    SchemaNotes,
    SchemaSummary,
)
from shuttle.errors import ConfigError, StoreError
from shuttle.graph.store import TARGET, Connection, plain

LOW_CARDINALITY = 12  # a property with at most this many distinct values lists them all
EXAMPLES = 3
MAX_VALUE_CHARS = 80  # longer strings are free text, not values worth listing
RANGE_TYPES = {"INTEGER", "FLOAT", "DATE", "LOCAL DATETIME", "ZONED DATETIME", "LOCAL TIME"}

_NODE_PROPERTIES = "CALL db.schema.nodeTypeProperties()"
_REL_PROPERTIES = "CALL db.schema.relTypeProperties()"
_VISUALIZATION = "CALL db.schema.visualization()"
_LABELS = "CALL db.labels()"
_REL_TYPES = "CALL db.relationshipTypes()"
_NODE_COUNT = "MATCH (x:$($label)) RETURN count(x) AS n"
_NODE_SAMPLE = "MATCH (x:$($label)) RETURN properties(x) AS p LIMIT $limit"
_REL_COUNT = "MATCH ()-[r:$($type)]->() RETURN count(r) AS n"
_REL_SAMPLE = "MATCH ()-[r:$($type)]->() RETURN properties(r) AS p LIMIT $limit"


def read_schema(conn: Connection, graph: str = "", *, sample: int = 5000) -> SchemaSummary:
    """Labels, properties and their types, relationship types and endpoints, and sample values.

    Works on a read-only connection. `sample` caps how many nodes (per label) and
    relationships (per type) are profiled; when a cap is hit `SchemaSummary.sampled` is true
    and no property is reported as having a complete value list from that sample.
    """
    try:
        labels = sorted(row["label"] for row in conn.execute(_LABELS).data())
        rel_types = sorted(row["relationshipType"] for row in conn.execute(_REL_TYPES).data())

        node_types: dict[str, dict[str, set[str]]] = {label: {} for label in labels}
        for row in conn.execute(_NODE_PROPERTIES).data():
            if row["propertyName"] is None:
                continue
            for label in row["nodeLabels"]:  # a multi-label node gives the property to each label
                types = node_types.setdefault(label, {}).setdefault(row["propertyName"], set())
                types.update(_base_type(t) for t in row["propertyTypes"])
        rel_props: dict[str, dict[str, set[str]]] = {t: {} for t in rel_types}
        for row in conn.execute(_REL_PROPERTIES).data():
            if row["propertyName"] is None:
                continue
            rel_type = row["relType"].removeprefix("[:").removesuffix("]").strip("`")
            types = rel_props.setdefault(rel_type, {}).setdefault(row["propertyName"], set())
            types.update(_base_type(t) for t in row["propertyTypes"])

        endpoints: dict[str, set[tuple[str, str]]] = {t: set() for t in rel_types}
        visualization = conn.execute(_VISUALIZATION).data()
        if visualization:
            label_of = {n.id: n.labels[0] for n in visualization[0]["nodes"] if n.labels}
            for rel in visualization[0]["relationships"]:
                if rel.start_node in label_of and rel.end_node in label_of:
                    endpoints.setdefault(rel.type, set()).add(
                        (label_of[rel.start_node], label_of[rel.end_node])
                    )

        sampled = False
        nodes = []
        for label in sorted(node_types):
            count = conn.execute(_NODE_COUNT, {"label": label}).data()[0]["n"]
            rows = conn.execute(_NODE_SAMPLE, {"label": label, "limit": sample}).data()
            complete = count <= len(rows)
            sampled = sampled or not complete
            nodes.append(
                NodeType(
                    label, count, _profile(node_types[label], [r["p"] for r in rows], complete)
                )
            )
        relationships = []
        for rel_type in sorted(rel_props):
            count = conn.execute(_REL_COUNT, {"type": rel_type}).data()[0]["n"]
            rows = conn.execute(_REL_SAMPLE, {"type": rel_type, "limit": sample}).data()
            complete = count <= len(rows)
            sampled = sampled or not complete
            relationships.append(
                RelationshipType(
                    rel_type,
                    count,
                    tuple(sorted(endpoints.get(rel_type, ()))),
                    _profile(rel_props[rel_type], [r["p"] for r in rows], complete),
                )
            )
    except relate.Error as exc:
        raise StoreError(f"could not read the schema: {exc}") from None
    return SchemaSummary(
        graph=graph,
        nodes=tuple(nodes),
        relationships=tuple(relationships),
        target=TARGET,
        sampled=sampled,
    )


def _base_type(declared: str) -> str:
    name = declared.replace(" NOT NULL", "").strip()
    return "LIST" if name.startswith("LIST") else name


def _profile(
    declared: dict[str, set[str]], rows: list[dict[str, Any]], complete: bool
) -> tuple[PropertyInfo, ...]:
    out = []
    for name in sorted(declared):
        types = declared[name]
        type_name = next(iter(types)) if len(types) == 1 else " | ".join(sorted(types))
        values = [row[name] for row in rows if row.get(name) is not None]
        out.append(_property(name, type_name, values, complete))
    return tuple(out)


def _property(name: str, type_name: str, values: list[Any], complete: bool) -> PropertyInfo:
    if not values or type_name == "LIST" or any(isinstance(v, list | dict) for v in values):
        return PropertyInfo(name, type_name)
    minimum = maximum = None
    if type_name in RANGE_TYPES:
        try:
            minimum, maximum = plain(min(values)), plain(max(values))
        except TypeError:
            minimum = maximum = None
    counts = Counter(plain(v) for v in values)
    if type_name == "STRING" and max(len(str(v)) for v in counts) > MAX_VALUE_CHARS:
        examples = tuple(str(v)[:MAX_VALUE_CHARS] for v, _ in counts.most_common(1))
        return PropertyInfo(name, type_name, examples)
    if len(counts) <= LOW_CARDINALITY:
        ordered = tuple(sorted(counts, key=lambda v: (str(type(v)), v)))
        return PropertyInfo(name, type_name, ordered, complete, minimum, maximum)
    examples = tuple(v for v, _ in sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0]))))
    return PropertyInfo(name, type_name, examples[:EXAMPLES], False, minimum, maximum)


# --------------------------------------------------------------------------- schema notes

NOTES_SECTIONS = ("labels", "relationships", "properties")


def notes_beside(store: str | Path) -> Path | None:
    """The schema notes file for a store: `<stem>.schema-notes.toml`, else
    `schema-notes.toml`, in the store's folder; None when there is neither."""
    path = Path(str(store))
    for candidate in (path.with_name(f"{path.stem}.schema-notes.toml"),
                      path.with_name("schema-notes.toml")):  # fmt: skip
        if candidate.is_file():
            return candidate
    return None


def load_schema_notes(path: str | Path) -> SchemaNotes:
    """Read a schema notes file: TOML tables `[labels]`, `[relationships]` and `[properties]`
    (keys "Owner.property"), each mapping a name to a one-line meaning. Text, never
    instructions: it is shown to models as a description of the data."""
    try:
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"schema notes {path} could not be read: {exc}") from None
    unknown = sorted(set(raw) - set(NOTES_SECTIONS))
    if unknown:
        raise ConfigError(f"schema notes {path}: unknown tables {unknown}; use {NOTES_SECTIONS}")
    tables: dict[str, dict[str, str]] = {}
    for section in NOTES_SECTIONS:
        table = raw.get(section, {})
        if not isinstance(table, dict) or not all(
            isinstance(v, str) and "\n" not in v.strip() for v in table.values()
        ):
            raise ConfigError(f"schema notes {path}: [{section}] maps names to one-line strings")
        tables[section] = {k: " ".join(v.split()) for k, v in table.items() if v.strip()}
    return SchemaNotes(tables["labels"], tables["relationships"], tables["properties"])
