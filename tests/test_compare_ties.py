"""Writer agreement when rows tie at an ORDER BY ... LIMIT cut. Pure; no store, no model."""

from shuttle.compare import agreeing_rows, ties_at_limit
from shuttle.contracts import QueryRows

Q1 = (
    "MATCH (p:Person)-[:ACTED_IN]->(m:Movie) "
    "RETURN m.title AS title, m.released AS year ORDER BY year LIMIT 3"
)
Q2 = (
    "MATCH (m:Movie) RETURN m.title AS title, m.released AS released "
    "ORDER BY m.released ASC LIMIT 3"
)


def t(columns, *rows):
    return QueryRows(tuple(columns), tuple(tuple(r) for r in rows))


def test_reproduction_results_differing_only_in_the_tied_rows_do_not_agree_today():
    a = t(("title", "year"), ("A", 1999), ("B", 2000), ("C", 2003))
    b = t(("title", "released"), ("A", 1999), ("B", 2000), ("D", 2003))  # C and D tie at 2003
    assert not agreeing_rows(a, b) and not agreeing_rows(a, b, projection=True)  # the bug
    assert ties_at_limit(Q1, a, Q2, b)  # the fix recognises the tie at the cut


def test_agree_on_boundary_ties_with_several_tied_rows_and_a_descending_sort():
    q = "MATCH (m:Movie) RETURN m.title AS title, count(*) AS n ORDER BY n DESC LIMIT 3"
    a = t(("title", "n"), ("A", 9), ("B", 5), ("C", 5))
    b = t(("title", "n"), ("A", 9), ("D", 5), ("E", 5))
    assert ties_at_limit(q, a, q, b)
    one = t(("title", "n"), ("X", 5), ("Y", 5), ("Z", 5))  # every row ties: nothing above
    other = t(("title", "n"), ("X", 5), ("Y", 5), ("W", 5))
    assert ties_at_limit(q, one, q, other)


def test_still_disagree_when_a_row_above_the_boundary_differs():
    a = t(("title", "year"), ("A", 1999), ("B", 2000), ("C", 2003))
    b = t(("title", "released"), ("A", 1999), ("Z", 2000), ("D", 2003))
    assert not ties_at_limit(Q1, a, Q2, b)
    c = t(("title", "released"), ("A", 1999), ("B", 2000), ("D", 2004))  # boundary value differs
    assert not ties_at_limit(Q1, a, Q2, c)


def test_still_disagree_when_the_counts_differ():
    a = t(("title", "year"), ("A", 1999), ("B", 2000), ("C", 2003))
    b = t(("title", "released"), ("A", 1999), ("B", 2000))
    assert not ties_at_limit(Q1, a, Q2, b)


def test_unchanged_without_a_limit_or_when_the_sort_column_is_unknown():
    no_limit = Q1.replace(" LIMIT 3", "")
    a = t(("title", "year"), ("A", 1999), ("B", 2000), ("C", 2003))
    b = t(("title", "released"), ("A", 1999), ("B", 2000), ("D", 2003))
    assert not ties_at_limit(no_limit, a, Q2, b)
    assert not ties_at_limit(Q1, a, no_limit.replace("ORDER BY m.released ASC", ""), b)
    unreturned = "MATCH (m:Movie) RETURN m.title AS title ORDER BY m.budget LIMIT 3"
    c = t(("title",), ("A",), ("B",), ("C",))
    d = t(("title",), ("A",), ("B",), ("D",))
    assert not ties_at_limit(unreturned, c, unreturned, d)  # sort column not returned
    no_order = "MATCH (m:Movie) RETURN m.title AS title LIMIT 3"
    assert not ties_at_limit(no_order, c, no_order, d)


def test_an_extra_tie_breaker_on_one_side_is_fine_but_another_direction_is_not():
    one = "MATCH (m:Movie) RETURN m.title AS title, m.released AS year ORDER BY year LIMIT 2"
    two = (
        "MATCH (m:Movie) RETURN m.title AS title, m.released AS year "
        "ORDER BY year, title DESC LIMIT 2"
    )
    desc = "MATCH (m:Movie) RETURN m.title AS title, m.released AS year ORDER BY year DESC LIMIT 2"
    a = t(("title", "year"), ("A", 1990), ("B", 2000))
    b = t(("title", "year"), ("A", 1990), ("C", 2000))
    assert ties_at_limit(one, a, two, b)
    assert not ties_at_limit(one, a, desc, b)
