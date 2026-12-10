"""Which labels and relationship types a statement names, read from its text.

`touched(text, labels, endpoints)` walks the node and relationship patterns of one Cypher
statement, in the order they are written, and returns the labels and relationships of the
schema they name. The live page (`shuttle try --web`) lights these up on its drawing of the
data's schema while the statement runs. It reads text only: nothing is run, and a name that is
not in the schema is left out.

A node written without a label takes the labels its variable was given elsewhere in the
statement. A relationship between two nodes is matched to the endpoints the schema has for its
type; when exactly one pair fits, an unlabelled end is taken to be that pair's label, because
the statement does walk through nodes of that label.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

_NAME = r"[A-Za-z_]\w*"
_STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_DYNAMIC = re.compile(r"\$\(\s*\$(" + _NAME + r")\s*\)")  # :$($label)
_LABELS = rf"(?:\s*:\s*{_NAME}(?:\s*[|&:]\s*:?\s*{_NAME})*)?"
_NODE = re.compile(
    rf"(?<![\w$])\(\s*(?P<var>{_NAME})?(?P<labels>{_LABELS})\s*"
    r"(?:\{[^{}]*\})?\s*(?:WHERE\b[^()]*)?\)"
)
_REL = re.compile(
    r"\s*(?P<left><)?-\s*(?:\[(?P<body>[^\[\]]*)\])?\s*-(?P<right>>)?\s*"
    r"(?:\+|\*|\{\s*\d*\s*,?\s*\d*\s*\})?\s*"
)
_REL_BODY = re.compile(rf"\s*(?:{_NAME})?(?P<types>(?:\s*:\s*{_NAME}(?:\s*\|\s*:?\s*{_NAME})*)?)")
_PREDICATE = re.compile(rf"\b(?P<var>{_NAME})\s*:\s*(?P<label>{_NAME})")


@dataclass(frozen=True)
class Touch:
    """A label, or a relationship type between two labels, that a statement names."""

    kind: str  # "label" or "relationship"
    name: str
    start: str = ""  # for a relationship: the label it leaves
    end: str = ""  # and the label it arrives at


def _names(part: str) -> list[str]:
    return re.findall(_NAME, part or "")


def touched(
    text: str,
    labels: Iterable[str],
    endpoints: Mapping[str, Iterable[tuple[str, str]]],
    params: Mapping[str, Any] | None = None,
) -> tuple[Touch, ...]:
    """The labels and relationships of the schema that `text` names, in the order written.

    `labels` are the schema's labels and `endpoints` maps each relationship type to its
    (start label, end label) pairs. `params` resolves a label or type given as a parameter
    (`(n:$($label))`)."""
    known = set(labels)
    pairs = {name: list(ends) for name, ends in endpoints.items()}
    clean = _STRING.sub("''", _COMMENT.sub(" ", text))

    def dynamic(match: re.Match[str]) -> str:
        value = (params or {}).get(match.group(1))
        return value if isinstance(value, str) and re.fullmatch(_NAME, value) else "_"

    clean = _DYNAMIC.sub(dynamic, clean)
    nodes = list(_NODE.finditer(clean))
    bound: dict[str, set[str]] = {}
    for node in nodes:
        named = {n for n in _names(node.group("labels")) if n in known}
        if node.group("var") and named:
            bound.setdefault(node.group("var"), set()).update(named)
    for predicate in _PREDICATE.finditer(clean):  # WHERE n:Label
        if predicate.group("label") in known:
            bound.setdefault(predicate.group("var"), set()).add(predicate.group("label"))

    def labels_of(node: re.Match[str]) -> list[str]:
        named = [n for n in _names(node.group("labels")) if n in known]
        if not named and node.group("var"):
            named = sorted(bound.get(node.group("var"), ()))
        return named

    out: list[Touch] = []

    def add(touch: Touch) -> None:
        if touch not in out:
            out.append(touch)

    for index, node in enumerate(nodes):
        mine = labels_of(node)
        for label in mine:
            add(Touch("label", label))
        if index + 1 == len(nodes):
            break
        after = nodes[index + 1]
        between = _REL.fullmatch(clean, node.end(), after.start())
        if between is None:
            continue
        theirs = labels_of(after)
        body = _REL_BODY.match(between.group("body") or "")
        types = [t for t in _names(body.group("types") if body else "") if t in pairs]
        if not types and ":" not in (between.group("body") or ""):
            # no type written: every type the schema has between the two labels
            types = sorted(pairs) if mine and theirs else []
        forward = not between.group("left")
        backward = not between.group("right")
        implied: list[str] = []
        for name in types:
            fits = []
            for start, end in pairs[name]:
                ways = []
                if forward:
                    ways.append((mine, theirs))
                if backward:
                    ways.append((theirs, mine))
                if any(
                    (not left or start in left) and (not right or end in right)
                    for left, right in ways
                ):
                    fits.append((start, end))
            for start, end in fits:
                add(Touch("relationship", name, start, end))
            if len(fits) == 1:  # the unlabelled end can only be this
                implied += fits[0]
        for label in implied:
            add(Touch("label", label))
    return tuple(out)


_CHANGED = re.compile(
    r"\b(SET|REMOVE|DELETE)\b(.*?)"
    r"(?=\b(?:MATCH|WITH|RETURN|CREATE|MERGE|SET|REMOVE|DELETE)\b|$)",
    re.S,
)
_MADE = re.compile(
    r"\b(?:CREATE|MERGE)\b(?P<pattern>[^;]*?)(?=\b(?:MATCH|WITH|RETURN|SET|ON)\b|$)", re.S
)


def written(text: str, labels: Iterable[str]) -> tuple[str, ...]:
    """The labels whose nodes a write statement changes or makes, read from its text: the
    labels of each variable after `SET`, `REMOVE` or `DELETE` (also in a comma-separated
    list), and the labels in a `CREATE` or `MERGE` pattern."""
    known = set(labels)
    clean = _STRING.sub("''", _COMMENT.sub(" ", text))
    bound: dict[str, list[str]] = {}
    for node in _NODE.finditer(clean):
        named = [n for n in _names(node.group("labels")) if n in known]
        if node.group("var") and named:
            bound.setdefault(node.group("var"), []).extend(named)
    out: list[str] = []
    for clause in _CHANGED.finditer(clean):
        for item in clause.group(2).split(","):
            var = re.match(rf"\s*({_NAME})", item)
            for label in bound.get(var.group(1), []) if var else []:
                if label not in out:
                    out.append(label)
    for made in _MADE.finditer(clean):
        for node in _NODE.finditer(made.group("pattern")):
            for label in _names(node.group("labels")):
                if label in known and label not in out:
                    out.append(label)
    return tuple(out)
