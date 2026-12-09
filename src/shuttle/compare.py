"""Compare two query results as values. Pure; used by the evaluation and by writer agreement.

Rows are compared as values only: column names and column order are ignored. Row order matters
only when the caller says the result is ordered.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections import Counter
from dataclasses import dataclass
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


# --------------------------------------------------------------------------- ties at a LIMIT
#
# `... ORDER BY k LIMIT n` over rows that tie on k at the cut returns an arbitrary choice among
# the tied rows, so two writers with the same reading can return results that differ only in
# which tied rows made it. `ties_at_limit` recognises exactly that case from the query texts.

_WORD = re.compile(r"[A-Za-z_]+")


def _top_level(text: str) -> str:
    """The text with string literals blanked and everything inside brackets blanked, so a
    keyword search sees only the outermost clauses."""
    out, depth, quote = [], 0, ""
    for ch in text:
        if quote:
            if ch == quote:
                quote = ""
            out.append(" ")
        elif ch in "'\"`":
            quote = ch
            out.append(" ")
        elif ch in "([{":
            depth += 1
            out.append(" ")
        elif ch in ")]}":
            depth = max(depth - 1, 0)
            out.append(" ")
        else:
            out.append(ch if depth == 0 else " ")
    return "".join(out)


def _split_items(text: str, blanked: str) -> list[str]:
    """`text` split at the commas that sit outside brackets (`blanked` is `_top_level(text)`)."""
    items, start = [], 0
    for i, ch in enumerate(blanked):
        if ch == ",":
            items.append(text[start:i])
            start = i + 1
    items.append(text[start:])
    return [item.strip() for item in items if item.strip()]


def _norm(expression: str) -> str:
    return " ".join(expression.replace("`", "").split()).casefold()


@dataclass(frozen=True)
class _Ordering:
    keys: tuple[str, ...]  # the ORDER BY expressions, normalised
    descending: tuple[bool, ...]
    outputs: dict[str, str]  # normalised select expression -> normalised output name


_TAIL = re.compile(r"\bLIMIT\s+(?:\d+|[$:]\w+)\s*;?\s*$", re.IGNORECASE)


def _ordering(query: str) -> _Ordering | None:
    """The final ORDER BY of a query that ends in a LIMIT, or None when it cannot be told."""
    text = query.strip()
    if not _TAIL.search(text):
        return None
    flat = _top_level(text)
    found = [m for m in re.finditer(r"\bORDER\s+BY\b", flat, re.IGNORECASE)]
    selects = [m for m in re.finditer(r"\b(?:RETURN|SELECT)\b", flat, re.IGNORECASE)]
    if not found or not selects or found[-1].start() < selects[-1].start():
        return None  # no ORDER BY after the final RETURN / SELECT (it sorts an earlier stage)
    order = found[-1]
    limit = _TAIL.search(flat)
    assert limit is not None
    clause = text[order.end() : limit.start()]
    clause_flat = flat[order.end() : limit.start()]
    skip = re.search(r"\b(?:SKIP|OFFSET)\b", clause_flat, re.IGNORECASE)
    if skip:
        return None  # a window that does not start at the top: not the plain top-n case
    keys, descending = [], []
    for item in _split_items(clause, clause_flat):
        match = re.match(r"(.*?)(?:\s+(ASC|ASCENDING|DESC|DESCENDING))?$", item, re.I | re.S)
        assert match is not None
        keys.append(_norm(match.group(1)))
        descending.append((match.group(2) or "").upper().startswith("DESC"))
    if not keys or "" in keys:
        return None
    start = selects[-1].end()
    stop = order.start()
    from_ = re.search(r"\bFROM\b", flat[start:stop], re.IGNORECASE)
    if from_:  # SQL: the select list ends at FROM
        stop = start + from_.start()
    listed = text[start:stop]
    outputs: dict[str, str] = {}
    for item in _split_items(listed, flat[start:stop]):
        item = re.sub(r"^\s*DISTINCT\b", "", item, flags=re.IGNORECASE)
        alias = re.match(r"(.*)\s+AS\s+(\S+)$", item, re.IGNORECASE | re.S)
        expression, name = (alias.group(1), alias.group(2)) if alias else (item, item)
        outputs[_norm(expression)] = _norm(name)
    return _Ordering(tuple(keys), tuple(descending), outputs)


def _sort_columns(ordering: _Ordering, columns: tuple[str, ...]) -> tuple[int, ...] | None:
    """The result column each sort key is, or None when any is not a returned column."""
    names = [_norm(c) for c in columns]
    found = []
    for key in ordering.keys:
        name = ordering.outputs.get(key, key)
        if name not in names and "." in name:
            name = name.rsplit(".", 1)[1]  # SQL names an unaliased `t.col` just `col`
        if names.count(name) != 1:
            return None
        found.append(names.index(name))
    return tuple(found)


def ties_at_limit(
    query_a: str, a: QueryRows, query_b: str, b: QueryRows, *, projection: bool = True
) -> bool:
    """Two results that differ only in which rows tied at the LIMIT made the cut.

    True when both queries end in an ORDER BY ... LIMIT whose sort keys are returned columns
    (the keys they share: one writer may add a tie-breaker the other lacks),
    both results have the same number of rows, the last row of each has the same sort values
    (the boundary), the rows strictly before the boundary agree on the shared columns, and every
    row that holds the boundary value sits at the end of its result. The rows before the
    boundary must agree as `agreeing_rows` says (`projection` as there). False whenever any of that
    cannot be established: the caller then compares the results as it always did."""
    order_a, order_b = _ordering(query_a), _ordering(query_b)
    if order_a is None or order_b is None:
        return False
    shared = min(len(order_a.keys), len(order_b.keys))  # one writer may add a tie-breaker
    if order_a.descending[:shared] != order_b.descending[:shared]:
        return False
    order_a = _Ordering(order_a.keys[:shared], order_a.descending[:shared], order_a.outputs)
    order_b = _Ordering(order_b.keys[:shared], order_b.descending[:shared], order_b.outputs)
    if len(a.rows) != len(b.rows) or not a.rows or a.truncated or b.truncated:
        return False
    at_a, at_b = _sort_columns(order_a, a.columns), _sort_columns(order_b, b.columns)
    if at_a is None or at_b is None:
        return False

    def split(rows: QueryRows, at: tuple[int, ...]) -> tuple[tuple[Any, ...], QueryRows] | None:
        keys = [tuple(_value(row[i]) for i in at) for row in rows.rows]
        boundary = keys[-1]
        held = [i for i, key in enumerate(keys) if key == boundary]
        if held != list(range(len(keys) - len(held), len(keys))):
            return None  # the result is not ordered by those keys
        above = QueryRows(rows.columns, rows.rows[: len(keys) - len(held)])
        return boundary, above

    left, right = split(a, at_a), split(b, at_b)
    same_width = len(a.columns) == len(b.columns)
    if left is None or right is None or left[0] != right[0]:
        return False
    return agreeing_rows(left[1], right[1], projection=projection and not same_width)
