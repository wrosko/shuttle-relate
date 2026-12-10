"""Value grounding: stored values of one property that a question may refer to.

Works on a read-only store and builds no index: it scans the distinct values of one property.
Label, type and property names travel as parameters, like every value.
"""

from __future__ import annotations

import re
from typing import Any

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection, plain

NODE = "node"
RELATIONSHIP = "relationship"

_MENTIONED = {
    NODE: """
MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL
WITH DISTINCT x[$property] AS v
WHERE toLower($question) CONTAINS toLower(toString(v))
RETURN v LIMIT $cap
""",
    RELATIONSHIP: """
MATCH ()-[x:$($owner)]->() WHERE x[$property] IS NOT NULL
WITH DISTINCT x[$property] AS v
WHERE toLower($question) CONTAINS toLower(toString(v))
RETURN v LIMIT $cap
""",
}
_CONTAINING = {
    NODE: """
MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL
WITH DISTINCT x[$property] AS v
WHERE any(term IN $terms WHERE toLower(toString(v)) CONTAINS term)
RETURN v LIMIT $cap
""",
    RELATIONSHIP: """
MATCH ()-[x:$($owner)]->() WHERE x[$property] IS NOT NULL
WITH DISTINCT x[$property] AS v
WHERE any(term IN $terms WHERE toLower(toString(v)) CONTAINS term)
RETURN v LIMIT $cap
""",
}
# values of a node property whose node has another text field the question names: the code
# "TX" of the states node whose name is "TEXAS" for a question that says "Texas"
_ALIASED = """
MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL
UNWIND keys(x) AS k
WITH x, k WHERE k <> $property AND x[k] IS :: STRING AND size(trim(x[k])) >= $min
  AND toLower($question) CONTAINS toLower(trim(x[k]))
RETURN DISTINCT x[$property] AS v, trim(x[k]) AS alias LIMIT $cap
"""
MIN_TERM = 3  # shorter terms match too much to be evidence
SCAN_CAP = 2000


def stored_values(
    conn: Connection,
    kind: str,
    owner: str,
    property: str,
    question: str,
    terms: tuple[str, ...] = (),
    *,
    limit: int = 8,
) -> tuple[Any, ...]:
    """Stored values of `owner.property` that the question may mean, best first.

    Values that appear in the question as whole words come first (longest first), then values
    that contain one of `terms`, ranked by how many terms they contain. `kind` is "node" (owner
    is a label) or "relationship" (owner is a type). Returns at most `limit` plain values.
    """
    if kind not in _MENTIONED:
        raise StoreError(f"unknown owner kind {kind!r}")
    lowered = tuple(dict.fromkeys(t.lower() for t in terms if len(t) >= MIN_TERM))
    params = {"owner": owner, "property": property, "cap": SCAN_CAP}
    try:
        mentioned = conn.execute(_MENTIONED[kind], {**params, "question": question}).data()
        containing = (
            conn.execute(_CONTAINING[kind], {**params, "terms": list(lowered)}).data()
            if lowered
            else []
        )
    except relate.Error as exc:
        raise StoreError(f"could not read values of {owner}.{property}: {exc}") from None

    text = question.lower()
    exact = [
        plain(row["v"])
        for row in mentioned
        if not isinstance(row["v"], bool) and _whole_words(str(row["v"]).lower(), text)
    ]
    exact.sort(key=lambda v: (-len(str(v)), str(v)))
    partial = [plain(row["v"]) for row in containing if not isinstance(row["v"], bool)]
    partial.sort(
        key=lambda v: (-sum(t in str(v).lower() for t in lowered), len(str(v)), str(v)),
    )
    out: list[Any] = []
    for value in exact + partial:
        if value not in out:
            out.append(value)
    return tuple(out[:limit])


def aliased_values(
    conn: Connection, kind: str, owner: str, property: str, question: str, *, limit: int = 3
) -> tuple[Any, ...]:
    """Values of `owner.property` on nodes whose other text field the question names as whole
    words, longest name first: the question says "Texas", the property holds the code "TX"
    of the node whose `name` is "TEXAS". Nothing for a relationship owner."""
    if kind != NODE:
        return ()
    params = {"owner": owner, "property": property, "question": question, "cap": SCAN_CAP}
    try:
        rows = conn.execute(_ALIASED, {**params, "min": MIN_TERM}).data()
    except relate.Error as exc:
        raise StoreError(f"could not read values of {owner}.{property}: {exc}") from None
    text = question.lower()
    named = [
        (len(row["alias"]), plain(row["v"]))
        for row in rows
        if not isinstance(row["v"], bool) and _whole_words(str(row["alias"]).lower(), text)
    ]
    out: list[Any] = []
    for _, value in sorted(named, key=lambda nv: (-nv[0], str(nv[1]))):
        if value not in out:
            out.append(value)
    return tuple(out[:limit])


def _whole_words(value: str, text: str) -> bool:
    if len(value) < 2:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text) is not None
