"""Compare two query results as values. Pure; used by the evaluation and by writer agreement.

Rows are compared as values only: column names and column order are ignored. Row order matters
only when the caller says the result is ordered.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections import Counter
from typing import Any

from shuttle.contracts import QueryRows

MAX_PROJECTIONS = 2000


def _value(value: Any) -> str:
    if isinstance(value, float):
        value = round(value, 6)
        if value == int(value):
            value = int(value)
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _rows(rows: QueryRows) -> list[tuple[str, ...]]:
    return [tuple(_value(v) for v in row) for row in rows.rows]


def same_rows(gold: QueryRows, got: QueryRows, *, ordered: bool) -> bool:
    """Equal results: the same rows of values, whatever the columns are called or their order."""
    if len(gold.columns) != len(got.columns) or len(gold.rows) != len(got.rows):
        return False
    a = [tuple(sorted(row)) for row in _rows(gold)]
    b = [tuple(sorted(row)) for row in _rows(got)]
    return a == b if ordered else Counter(a) == Counter(b)


def agreeing_rows(a: QueryRows, b: QueryRows, *, projection: bool = False) -> bool:
    """Two independently written queries returned the same table: the same rows once the
    columns of one are put in some single order (names are ignored, row order is ignored).

    Stricter than `same_rows`, which sorts the values inside each row and so would call
    {(x, y), (p, q)} and {(y, x), (p, q)} equal. With `projection` the two may differ in
    width: the narrower one must equal a selection of the wider one's columns, row for row
    (the writers found the same things and chose to show more or less about each).
    """
    wide, narrow = (a, b) if len(a.columns) >= len(b.columns) else (b, a)
    width = len(narrow.columns)
    if len(a.rows) != len(b.rows) or width == 0:
        return False
    if len(wide.columns) != width and not projection:
        return False
    rows_wide, rows_narrow = _rows(wide), _rows(narrow)
    target = Counter(rows_narrow)
    in_narrow = [Counter(row[i] for row in rows_narrow) for i in range(width)]
    in_wide = [Counter(row[j] for row in rows_wide) for j in range(len(wide.columns))]
    # column i of the narrow table can only be a wide column that holds the same values
    fits = [[j for j, held in enumerate(in_wide) if held == in_narrow[i]] for i in range(width)]
    orders = (order for order in itertools.product(*fits) if len(set(order)) == width)
    for order in itertools.islice(orders, MAX_PROJECTIONS):
        if Counter(tuple(row[j] for j in order) for row in rows_wide) == target:
            return True
    return False


def lenient_rows(gold: QueryRows, got: QueryRows) -> bool:
    """One result equals the other after dropping some of its columns, compared as sets."""
    wide, narrow = (gold, got) if len(gold.columns) >= len(got.columns) else (got, gold)
    width = len(narrow.columns)
    if width == 0:
        return False
    target = {tuple(sorted(row)) for row in _rows(narrow)}
    wide_rows = _rows(wide)
    choices = itertools.combinations(range(len(wide.columns)), width)
    for keep in itertools.islice(choices, MAX_PROJECTIONS):
        if {tuple(sorted(row[i] for i in keep)) for row in wide_rows} == target:
            return True
    return False


def overlap_rows(gold: QueryRows, got: QueryRows) -> bool:
    """The loosest reading of "the same answer": the same number of rows, and some column of
    one holds exactly the values of some column of the other (the same things were found;
    what is shown about each differs). A coincidence can pass it, a different LIMIT cannot."""
    if len(gold.rows) != len(got.rows) or not gold.rows:
        return False
    rows_a, rows_b = _rows(gold), _rows(got)
    in_a = [Counter(row[i] for row in rows_a) for i in range(len(gold.columns))]
    in_b = [Counter(row[j] for row in rows_b) for j in range(len(got.columns))]
    return any(a == b for a in in_a for b in in_b)


def rows_digest(rows: QueryRows) -> str:
    """A short fingerprint of a result, whatever its row order, for spotting a changed answer
    to the same query (so the columns are compared in place)."""
    counted = sorted(Counter(_rows(rows)).items())
    text = json.dumps([len(rows.columns), counted, rows.truncated], ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:24]
