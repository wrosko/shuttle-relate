"""Measurement helpers for the template search (`scripts/retrieval_eval.py`).

`arm_ranking` runs one arm of the one-statement hybrid search on its own and returns the
template ids it ranks, best first, so each arm's recall can be reported beside the fused
statement's. `schema_distractors` writes plausible stored queries from a schema alone (one
label, one property, one relationship at a time), used to pad a registry past the size a
question set gives. Nothing here runs on the ask path.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shuttle.contracts import SchemaSummary
from shuttle.graph import teach
from shuttle.graph.retrieval import _ARM_PARAMS, _run, humanize, lucene_text

_PHRASING_ARMS = {
    "phrasing_text": (teach._ARM_PHRASING_TEXT, ("graph", "qtext", "kq", "k", "c", "all",
                                                  "w_phrasing")),
    "phrasing_vector": (teach._ARM_PHRASING_VECTOR, ("graph", "qvec", "kq", "k", "c", "all",
                                                      "w_phrasing")),
}  # fmt: skip
ARMS = ("fulltext", "vector", "graph", "phrasing_text", "phrasing_vector")


def arm_ranking(
    conn: Any,
    arm: str,
    graph: str,
    question: str,
    qvec: Sequence[float] | None,
    *,
    k: int = 30,
    ke: int = 8,
    kq: int = 60,
    c: int = 60,
) -> tuple[str, ...]:
    """Template ids one arm returns for the question, best first (servable templates only)."""
    statement, names = {**_ARM_PARAMS, **_PHRASING_ARMS}[arm]
    params: dict[str, Any] = {
        "graph": graph, "qtext": lucene_text(question), "k": k, "ke": ke, "kq": kq, "c": c,
        "all": False, "w_bm25": 1.0, "w_vec": 1.0, "w_graph": 1.0, "w_phrasing": 1.0,
        "qvec": [float(x) for x in qvec] if qvec is not None else None,
    }  # fmt: skip
    rows = _run(
        conn,
        "CALL {" + statement + "} RETURN t.id AS id, part ORDER BY part DESC, id",
        {name: params[name] for name in names},
    )
    return tuple(dict.fromkeys(row["id"] for row in rows))


def _ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _key_property(node) -> str | None:
    names = [p.name for p in node.properties]
    for preferred in ("name", "title", "id"):
        if preferred in names:
            return preferred
    strings = [p.name for p in node.properties if p.type == "STRING" and p.values]
    return strings[0] if strings else None


def schema_distractors(schema: SchemaSummary) -> list[tuple[str, str, dict[str, Any]]]:
    """(question, Cypher, parameters) stored queries derived from the schema alone, in a fixed
    order: a property of one named node, counts per property value, nodes with a given value,
    the highest and lowest by a numeric property, and the neighbours of a named node along each
    relationship type. Names and values come from the schema; values travel as parameters."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    by_label = {n.label: n for n in schema.nodes}
    for node in schema.nodes:
        label, words = _ident(node.label), humanize(node.label)
        key = _key_property(node)
        key_info = node.property(key) if key else None
        examples = key_info.values[:3] if key_info is not None else ()
        for prop in node.properties:
            if prop.name == key or prop.type in ("LIST", "MAP"):
                continue
            p, pwords = _ident(prop.name), humanize(prop.name)
            for example in examples if key else ():
                out.append((
                    f"What is the {pwords} of the {words} {example}?",
                    f"MATCH (n:{label} {{{_ident(key)}: $key}}) RETURN n.{p} AS {p}",
                    {"key": example},
                ))  # fmt: skip
            if prop.values_complete and 1 < len(prop.values) <= 12:
                out.append((
                    f"How many {words} records are there per {pwords}?",
                    f"MATCH (n:{label}) RETURN n.{p} AS {p}, count(*) AS n ORDER BY n DESC",
                    {},
                ))  # fmt: skip
                value = prop.values[0]
                shown = _ident(key) if key else p
                out.append((
                    f"List the {words} records whose {pwords} is {value}.",
                    f"MATCH (n:{label}) WHERE n.{p} = $value RETURN n.{shown} AS {shown} "
                    "LIMIT 25",
                    {"value": value},
                ))  # fmt: skip
            if prop.type in ("INTEGER", "FLOAT"):
                out.append((
                    f"What is the average {pwords} of {words} records?",
                    f"MATCH (n:{label}) RETURN avg(n.{p}) AS average_{prop.name}",
                    {},
                ))  # fmt: skip
                for group in node.properties:
                    if group.values_complete and 1 < len(group.values) <= 12:
                        g = _ident(group.name)
                        out.append((
                            f"What is the total {pwords} of {words} records per "
                            f"{humanize(group.name)}?",
                            f"MATCH (n:{label}) RETURN n.{g} AS {g}, sum(n.{p}) AS total "
                            "ORDER BY total DESC",
                            {},
                        ))  # fmt: skip
            if prop.type in ("INTEGER", "FLOAT") and key:
                for way, word in (("DESC", "highest"), ("ASC", "lowest")):
                    out.append((
                        f"Which {words} records have the {word} {pwords}?",
                        f"MATCH (n:{label}) WHERE n.{p} IS NOT NULL RETURN n.{_ident(key)} AS "
                        f"{_ident(key)}, n.{p} AS {p} ORDER BY n.{p} {way} LIMIT 10",
                        {},
                    ))  # fmt: skip
    for rel in schema.relationships:
        for start, end in rel.endpoints:
            a, b = by_label.get(start), by_label.get(end)
            if a is None or b is None:
                continue
            ka, kb = _key_property(a), _key_property(b)
            info = a.property(ka) if ka else None
            if not (ka and kb and info is not None and info.values):
                continue
            rwords = humanize(rel.type)
            out.append((
                f"Which {humanize(end)} records is the {humanize(start)} {info.values[0]} "
                f"linked to by {rwords}?",
                f"MATCH (a:{_ident(start)} {{{_ident(ka)}: $key}})-[:{_ident(rel.type)}]->"
                f"(b:{_ident(end)}) RETURN b.{_ident(kb)} AS {_ident(kb)} LIMIT 25",
                {"key": info.values[0]},
            ))  # fmt: skip
            info_b = b.property(kb)
            if info_b is not None and info_b.values:
                out.append((
                    f"Which {humanize(start)} records point to the {humanize(end)} "
                    f"{info_b.values[0]} through {rwords}?",
                    f"MATCH (a:{_ident(start)})-[:{_ident(rel.type)}]->(b:{_ident(end)} "
                    f"{{{_ident(kb)}: $key}}) RETURN a.{_ident(ka)} AS {_ident(ka)} LIMIT 25",
                    {"key": info_b.values[0]},
                ))  # fmt: skip
            out.append((
                f"How many {humanize(end)} records does each {humanize(start)} have through "
                f"{rwords}?",
                f"MATCH (a:{_ident(start)})-[:{_ident(rel.type)}]->(b:{_ident(end)}) RETURN "
                f"a.{_ident(ka)} AS {_ident(ka)}, count(b) AS n ORDER BY n DESC LIMIT 25",
                {},
            ))  # fmt: skip
    return out
