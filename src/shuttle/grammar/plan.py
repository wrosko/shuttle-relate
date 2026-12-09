"""Grammar contracts: the plan a question compiles to, the settings and the stage result.

Pure dataclasses; no provider, graph or file imports.

The grammar expresses exactly this family of queries:

    one path of up to `max_hops` relationships, read from the schema
    up to `max_filters` conditions, each comparing one property on the path with one value
    one returned property, or one aggregate, or one aggregate grouped by one property
    optional ordering and row limit
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shuttle.contracts import CompiledQuery

OUT, IN, ANY = "out", "in", "any"
ARROWS = {OUT: ">", IN: "<", ANY: "~"}
AGGREGATES = ("none", "count", "avg", "sum", "min", "max")
NUMERIC_TYPES = frozenset({"INTEGER", "FLOAT"})
TEMPORAL_CAST = {"DATE": "date", "LOCAL DATETIME": "localdatetime", "ZONED DATETIME": "datetime"}
OPERATORS = {
    "eq": "=",
    "ne": "<>",
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
    "contains": "CONTAINS",
}


@dataclass(frozen=True)
class Step:
    """One hop: follow `rel_type` in `direction` (out, in, any) to a node labelled `to_label`."""

    rel_type: str
    direction: str
    to_label: str

    @property
    def key(self) -> str:
        return f"{self.rel_type}{ARROWS[self.direction]}{self.to_label}"


@dataclass(frozen=True)
class Filter:
    """`ref` (e.g. "n0.name", "r1.since") compared with `value` using an OPERATORS key."""

    ref: str
    operator: str
    value: Any


@dataclass(frozen=True)
class Plan:
    """Everything the compiler needs. Node variables are n0, n1, ...; relationships r1, r2, ...

    `answer` and `order_by` are property refs ("n1.title"); `order_by` may also be
    "aggregate". `aggregate_target` is a node variable for count and a property ref otherwise.
    """

    start: str
    steps: tuple[Step, ...] = ()
    filters: tuple[Filter, ...] = ()
    answer: str | None = None
    aggregate: str = "none"
    aggregate_target: str | None = None
    order: str = "none"  # none | asc | desc
    order_by: str | None = None
    limit: int | None = None


@dataclass(frozen=True)
class Compiled:
    """The grammar produced a query."""

    plan: Plan
    query: CompiledQuery


EXPRESSIBLE_INSTRUCTIONS = (
    "Can this question be answered exactly by ONE query of this limited form: a single chain "
    "of node types joined by relationships in the schema; at most {max_filters} conditions, "
    "each comparing one property with one value stated in the question; one returned property, "
    "or one count/average/sum/minimum/maximum, optionally per value of one property; optional "
    "ordering and row limit? Answer no if it needs anything else, or data the schema lacks."
)
FAITHFUL_INSTRUCTIONS = (
    "Does this query answer the question completely and exactly? Every condition in the "
    "question must be applied, nothing asked for may be missing, and what is returned must be "
    "what was asked. Answer no if any condition, grouping or requested output is dropped, "
    "added or approximated."
)


@dataclass(frozen=True)
class GrammarSettings:
    """Named knobs of the grammar engine. Thresholds are probabilities in [0, 1]."""

    max_hops: int = 3
    max_filters: int = 2
    min_expressible: float = 0.7  # below this p(expressible) the grammar refuses
    min_probability: float = 0.4  # below this a choice is too uncertain to compile
    min_faithful: float = 0.6  # below this p(query answers the question) it refuses
    verify: bool = True  # ask the faithfulness question after compiling
    value_candidates: int = 8  # stored values offered for one string filter
    token_candidates: int = 6  # question words offered as "contains" values
    expressible_instructions: str = EXPRESSIBLE_INSTRUCTIONS
    faithful_instructions: str = FAITHFUL_INSTRUCTIONS
