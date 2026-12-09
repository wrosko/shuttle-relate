"""Evidence about a schema element, computed from sampled rows. Pure: no I/O.

For every property: null rate, distinct count, uniqueness, value format (date, e-mail, id
pattern, money, ...), the most common values with their shares, range and mean; for a
low-cardinality property, what else differs between the rows holding each value (which other
properties are filled, how a number's mean moves). For a relationship type: the labels it
joins, how many nodes on each side take part and the fan-out. The text is what a describer
model reads, and what is stored as the evidence of a drafted meaning.
"""

from __future__ import annotations

import contextlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

LOW_CARDINALITY = 12
TOP_VALUES = 8
MAX_CONTRASTS = 4

_FORMATS = (
    ("e-mail addresses", re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)),
    ("URLs", re.compile(r"^https?://", re.I)),
    ("date-times", re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")),
    ("dates", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("domain names", re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", re.I)),
    ("version strings", re.compile(r"^v?\d+\.\d+(\.\d+)*$")),
    ("digit strings", re.compile(r"^\d+$")),
)
_ID = re.compile(r"^([A-Za-z]{1,6})[-_]([A-Za-z0-9]*\d[A-Za-z0-9-]*)$")


@dataclass(frozen=True)
class PropertyProfile:
    name: str
    type: str
    text: str  # the evidence line
    values: tuple[Any, ...] = ()  # every distinct value of a coded field (few values), else ()


def value_format(values: Sequence[Any]) -> str:
    """What the values look like, from their text form; "" when nothing stands out."""
    texts = [str(v) for v in values if not isinstance(v, bool | list | dict)]
    if not texts:
        return ""
    if all(isinstance(v, bool) for v in values):
        return "booleans"
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
        numbers = [float(v) for v in values]
        if all(n.is_integer() for n in numbers):
            return "whole numbers"
        if all(abs(round(n, 2) - n) < 1e-9 for n in numbers):
            return "numbers with at most two decimals (money-like)"
        return "decimal numbers"
    prefixes = Counter()
    for text in texts:
        match = _ID.match(text)
        if match is None:
            prefixes = Counter()
            break
        prefixes[match[1]] += 1
    if prefixes:
        listed = ", ".join(prefix for prefix, _ in prefixes.most_common(3))
        return f"identifiers with prefix {listed} (like {texts[0]})"
    for name, pattern in _FORMATS:
        if all(pattern.match(text) for text in texts):
            return name
    lengths = [len(text) for text in texts]
    if max(lengths) <= 3 and all(text.isupper() or text.isdigit() for text in texts):
        return "short codes"
    if sum(lengths) / len(lengths) > 40:
        return "free text"
    if all(len(text.split()) >= 2 for text in texts) and all(text[:1].isupper() for text in texts):
        return "capitalised multi-word names"
    return ""


def _show(value: Any) -> str:
    text = str(value)
    return f'"{text[:60]}"' if isinstance(value, str) else text


def _numbers(values: Sequence[Any]) -> list[float]:
    return [float(v) for v in values if isinstance(v, int | float) and not isinstance(v, bool)]


def property_profile(
    name: str, type_name: str, rows: Sequence[Mapping[str, Any]], others: Sequence[str] = ()
) -> PropertyProfile:
    """The evidence line for one property over the sampled rows of its owner. `others` are
    the owner's other property names, for the contrasts of a low-cardinality property."""
    total = len(rows)
    values = [row[name] for row in rows if row.get(name) is not None]
    parts = [f"{name} {type_name}"]
    if not total or not values:
        return PropertyProfile(name, type_name, "; ".join([*parts, "no values sampled"]))
    hashable = [tuple(v) if isinstance(v, list) else v for v in values]
    counts = Counter(hashable)
    missing = 1 - len(values) / total
    parts.append(f"missing on {missing:.0%} of {total}" if missing else "always present")
    if len(counts) == len(values) and len(values) > 1:
        parts.append("every value distinct")
    else:
        parts.append(f"{len(counts)} distinct")
    flat = [x for v in values for x in (v if isinstance(v, list) else [v])]
    look = value_format(flat)
    if look:
        parts.append(("lists of " if any(isinstance(v, list) for v in values) else "") + look)
    numbers = _numbers(values)
    if numbers and len(numbers) == len(values):
        mean = sum(numbers) / len(numbers)
        zero = sum(1 for n in numbers if n == 0) / len(numbers)
        parts.append(f"range {min(numbers):g}..{max(numbers):g}, mean {mean:.4g}")
        if zero >= 0.05:
            parts.append(f"{zero:.0%} are 0")
    elif type_name != "STRING" and not any(isinstance(v, bool | list) for v in values):
        with contextlib.suppress(TypeError):
            parts.append(f"range {min(values)}..{max(values)}")
    distinct: tuple[Any, ...] = ()
    if len(counts) <= LOW_CARDINALITY and len(counts) < len(values):
        listed = ", ".join(
            f"{_show(v)} {n} ({n / len(values):.0%})" for v, n in counts.most_common(TOP_VALUES)
        )
        parts.append(f"values: {listed}")
        if type_name not in ("FLOAT", "BOOLEAN"):  # amounts and flags are not codes
            distinct = tuple(sorted(counts, key=str))
        contrast = contrasts(name, rows, others)
        if contrast:
            parts.append("differences between its values: " + "; ".join(contrast))
    else:
        examples = ", ".join(_show(v) for v, _ in counts.most_common(3))
        parts.append(f"e.g. {examples}")
    return PropertyProfile(name, type_name, "; ".join(parts), distinct)


def contrasts(name: str, rows: Sequence[Mapping[str, Any]], others: Sequence[str]) -> list[str]:
    """How the rows holding each value of a low-cardinality property differ: another property
    that is filled for one value and empty for another, or a number whose mean moves a lot."""
    groups: dict[Any, list[Mapping[str, Any]]] = {}
    for row in rows:
        value = row.get(name)
        if value is not None and not isinstance(value, list | dict):
            groups.setdefault(value, []).append(row)
    groups = {v: g for v, g in groups.items() if len(g) >= 2}
    if len(groups) < 2:
        return []
    scored: list[tuple[float, str]] = []
    for other in others:
        if other == name:
            continue
        filled = {v: sum(1 for r in g if r.get(other) is not None) / len(g)
                  for v, g in groups.items()}  # fmt: skip
        spread = max(filled.values()) - min(filled.values())
        if spread >= 0.5:
            listed = ", ".join(f"{_show(v)} {share:.0%}" for v, share in sorted(
                filled.items(), key=lambda kv: str(kv[0])))  # fmt: skip
            scored.append((spread + 1, f"{other} is filled for {listed}"))
            continue
        means = {}
        for value, group in groups.items():
            numbers = _numbers([r.get(other) for r in group if r.get(other) is not None])
            if numbers:
                means[value] = sum(numbers) / len(numbers)
        if len(means) >= 2:
            low, high = min(means.values()), max(means.values())
            if high > 0 and (low == 0 or high / max(low, 1e-9) >= 3):
                listed = ", ".join(f"{_show(v)} {m:.4g}" for v, m in sorted(
                    means.items(), key=lambda kv: str(kv[0])))  # fmt: skip
                scored.append((0.5, f"mean {other} is {listed}"))
    scored.sort(key=lambda item: -item[0])
    return [text for _, text in scored[:MAX_CONTRASTS]]


def relationship_line(
    rel_type: str, start: str, end: str, shape: Mapping[str, int], start_count: int,
    end_count: int,
) -> str:  # fmt: skip
    """The evidence line for one (start)-[type]->(end) pattern: counts and fan-out."""
    n, starts, ends = shape.get("n", 0), shape.get("starts", 0), shape.get("ends", 0)
    if not n:
        return f"(:{start})-[:{rel_type}]->(:{end}): none sampled"
    parts = [
        f"(:{start})-[:{rel_type}]->(:{end}): {n} relationships",
        f"{starts} of {start_count} {start} nodes have one ({n / starts:.1f} each on average)",
        f"{ends} of {end_count} {end} nodes are pointed at ({n / ends:.1f} each on average)",
    ]
    return "; ".join(parts)
