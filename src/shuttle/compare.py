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
    {(x, y), (p, q)} and {(y, x), (p, q)} equal. With `projection` the two need only agree on
    the columns they share (see `shared_columns_agree`).
    """
    if projection:
        return shared_columns_agree(a, b)
    width = len(a.columns)
    if len(a.rows) != len(b.rows) or width == 0 or len(b.columns) != width:
        return False
    rows_a, rows_b = _rows(a), _rows(b)
    target = Counter(rows_b)
    in_b = [Counter(row[i] for row in rows_b) for i in range(width)]
    in_a = [Counter(row[j] for row in rows_a) for j in range(width)]
    fits = [[j for j, held in enumerate(in_a) if held == in_b[i]] for i in range(width)]
    orders = (order for order in itertools.product(*fits) if len(set(order)) == width)
    for order in itertools.islice(orders, MAX_PROJECTIONS):
        if Counter(tuple(row[j] for j in order) for row in rows_a) == target:
            return True
    return False


def _numeric(column: list[Any]) -> bool:
    present = [v for v in column if v is not None]
    return bool(present) and all(
        isinstance(v, int | float) and not isinstance(v, bool) for v in present
    )


def _name(column: str) -> str:
    return column.strip().strip("`").casefold()


def shared_columns_agree(a: QueryRows, b: QueryRows) -> bool:
    """Two results agree on the columns they share, and nothing they disagree on matters.

    A column of one result is shared with a column of the other when both have the same
    name, or when their values prove it: the same values, and either more than one distinct
    value, a one-row result or numbers. Names are left out only where the values prove the
    match. They agree when, for one pairing of shared columns,

    - both have the same number of rows (and some columns);
    - the rows are equal on the shared columns (as multisets);
    - same-named columns are shared and hold the same values;
    - the numeric columns are shared, except extra measures shown by one side only: when
      both sides have a numeric column the other cannot match, they computed different
      things (a count of tickets against a count of incidents);
    - the shared columns tell the rows apart as well as the whole result does, so an
      unshared column is only a side attribute of the rows both found (a different
      identity column cannot hide behind a shared low-information one).
    """
    if len(a.rows) != len(b.rows) or not a.columns or not b.columns:
        return False
    if not a.rows:
        return True  # both empty: the same (non-)answer, which confirms nothing by itself
    rows_a, rows_b = _rows(a), _rows(b)
    cols_a = [[row[i] for row in a.rows] for i in range(len(a.columns))]
    cols_b = [[row[j] for row in b.rows] for j in range(len(b.columns))]
    held_a = [Counter(row[i] for row in rows_a) for i in range(len(a.columns))]
    held_b = [Counter(row[j] for row in rows_b) for j in range(len(b.columns))]
    one_row = len(a.rows) == 1
    named: dict[int, int] = {}
    for i, name in enumerate(a.columns):
        for j, other in enumerate(b.columns):
            if _name(name) == _name(other):
                if held_a[i] != held_b[j]:
                    return False  # the same column, different values
                named[i] = j
    proven = [
        [
            j
            for j in range(len(b.columns))
            if held_a[i] == held_b[j]
            and (one_row or len(held_a[i]) > 1 or (_numeric(cols_a[i]) and _numeric(cols_b[j])))
        ]
        for i in range(len(a.columns))
    ]
    numeric_a = {i for i, column in enumerate(cols_a) if _numeric(column)}
    numeric_b = {j for j, column in enumerate(cols_b) if _numeric(column)}
    # for each column of a: its forced partner, else any proven partner, else unshared (None)
    choices = []
    for i in range(len(a.columns)):
        if i in named:
            choices.append([named[i]])
        else:
            options: list[int | None] = [j for j in proven[i] if j not in named.values()]
            choices.append([*options, None])
    distinct_a, distinct_b = len(set(rows_a)), len(set(rows_b))
    for pairing in itertools.islice(itertools.product(*choices), MAX_PROJECTIONS):
        pairs = [(i, j) for i, j in enumerate(pairing) if j is not None]
        partners = [j for _, j in pairs]
        if not pairs or len(set(partners)) != len(partners):
            continue
        if numeric_a - {i for i, _ in pairs} and numeric_b - set(partners):
            continue  # each side has a measure the other does not match
        left = Counter(tuple(row[i] for i, _ in pairs) for row in rows_a)
        right = Counter(tuple(row[j] for _, j in pairs) for row in rows_b)
        if left != right:
            continue
        if len(left) == distinct_a and len(right) == distinct_b:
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
