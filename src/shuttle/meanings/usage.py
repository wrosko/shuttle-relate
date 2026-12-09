"""Which schema elements an approved query used, and in what role. Pure: no I/O.

This is what `shuttle.graph.meanings.MeaningStore.record_uses` writes as evidence on the
elements' meanings when two writers agree on a query or the caller picks a reading.
"""

from __future__ import annotations

from collections.abc import Sequence

from shuttle.contracts import ParameterSpec, SchemaSummary
from shuttle.meanings.model import Use


def uses_of(
    elements: Sequence[str], parameters: Sequence[ParameterSpec], schema: SchemaSummary
) -> list[Use]:
    """One `Use` per element name ("Label", "TYPE", "Owner.property"). A property a parameter
    is compared with says so; when the compared value is one of the property's noted coded
    values, the use also counts for that value's meaning."""
    by_property: dict[str, list[ParameterSpec]] = {}
    for spec in parameters:
        if spec.role == "compare" and spec.owner and spec.property:
            by_property.setdefault(f"{spec.owner}.{spec.property}", []).append(spec)
    out: list[Use] = []
    for name in elements:
        if "." not in name:
            word = "label matched" if schema.node(name) is not None else "relationship followed"
            out.append(Use(name, word))
            continue
        specs = by_property.get(name, [])
        if not specs:
            out.append(Use(name, "returned or computed on"))
            continue
        owner, prop = name.rsplit(".", 1)
        holder = schema.node(owner) or schema.relationship(owner)
        info = holder.property(prop) if holder is not None else None
        for spec in specs:
            values = spec.example if isinstance(spec.example, list | tuple) else [spec.example]
            noted = [str(v) for v in values if info is not None and info.value_note(v)]
            note = f"filter {spec.operator} {_short(spec.example)}"
            for value in noted or [""]:
                out.append(Use(name, note, value))
    return out


def _short(value: object) -> str:
    text = str(value)
    return text if len(text) <= 40 else text[:37] + "..."
