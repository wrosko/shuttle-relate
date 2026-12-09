from __future__ import annotations

from shuttle.blindspot import (
    Coverage,
    ValueFilter,
    coverage,
    named,
    note,
    value_filters,
    values_used,
)
from shuttle.contracts import ParameterSpec

STATUSES = ["paid", "open", "overdue", "refunded", "void"]


def spec(name: str, owner: str = "Invoice", prop: str = "status", op: str = "=", t: str = "STRING"):
    return ParameterSpec(name, t, "compare", owner, prop, op)


def one(text: str, specs: tuple[ParameterSpec, ...] = ()) -> ValueFilter:
    (f,) = value_filters(text, specs)
    return f


def test_case_when_with_three_parameters():
    text = (
        "MATCH (i:Invoice) RETURN sum(CASE WHEN i.status = $paid THEN 1 ELSE 0 END) AS a, "
        "sum(CASE WHEN i.status = $open THEN 1 ELSE 0 END) AS b, "
        "sum(CASE WHEN i.status = $overdue THEN 1 ELSE 0 END) AS c"
    )
    specs = tuple(spec(n) for n in ("paid", "open", "overdue"))
    f = one(text, specs)
    assert (f.element, f.params, f.constants, f.negated) == (
        "Invoice.status",
        ("open", "overdue", "paid"),
        (),
        False,
    )
    used = values_used(f, {"paid": "paid", "open": "open", "overdue": "overdue"})
    c = coverage(f, used, STATUSES)
    assert c == Coverage("Invoice.status", ("open", "overdue", "paid"), ("refunded", "void"))
    assert c.total == 5
    assert note(c) == "reads 3 of 5 values of Invoice.status; leaves out refunded, void"


def test_text_parameters_without_specs():
    f = one("MATCH (i:Invoice) WHERE i.status = $s RETURN i")
    assert f.params == ("s",)
    assert values_used(f, {"s": "paid"}) == ("paid",)
    assert values_used(f, {}) is None
    assert values_used(f, {"s": 3}) is None


def test_pattern_map_literals_and_params():
    f = one("MATCH (:Invoice {status: 'paid', n: 3}) RETURN count(*)")
    assert f.element == "Invoice.status" and f.constants == ("paid",)
    both = value_filters("MATCH (c:Customer {segment: $segment, tier: 'gold'}) RETURN c")
    assert [(x.element, x.params, x.constants) for x in both] == [
        ("Customer.segment", ("segment",), ()),
        ("Customer.tier", (), ("gold",)),
    ]


def test_in_list_literal_and_double_quotes():
    f = one("MATCH (i:Invoice) WHERE i.status IN ['paid', \"open\", 'it\\'s'] RETURN i")
    assert f.constants == ("it's", "open", "paid")
    assert value_filters("MATCH (i:Invoice) WHERE i.status IN ['paid', 3] RETURN i") == ()


def test_in_list_parameter():
    f = one(
        "MATCH (i:Invoice) WHERE i.status IN $statuses RETURN i",
        (spec("statuses", t="LIST", op="IN"),),
    )
    assert f.params == ("statuses",)
    assert values_used(f, {"statuses": ["paid", "open"]}) == ("open", "paid")
    assert values_used(f, {"statuses": ["paid", 2]}) is None


def test_reversed_comparison():
    f = one("MATCH (i:Invoice) WHERE 'paid' = i.status RETURN i")
    assert f.constants == ("paid",)


def test_negated_forms():
    f = one("MATCH (i:Invoice) WHERE i.status <> 'void' RETURN i")
    assert f.negated and f.constants == ("void",)
    g = one("MATCH (i:Invoice) WHERE NOT i.status IN ['void', 'refunded'] RETURN i")
    assert g.negated
    c = coverage(f, ["void"], STATUSES)
    assert c is not None and c.reads == ("open", "overdue", "paid", "refunded")
    assert note(c) == "reads 4 of 5 values of Invoice.status; leaves out void"
    assert value_filters("MATCH (i:Invoice) WHERE i.status NOT IN ['a'] RETURN i") == ()


def test_mixed_positive_and_negative_is_silent():
    text = "MATCH (i:Invoice) WHERE i.status = 'paid' OR i.status <> 'void' RETURN i"
    assert value_filters(text) == ()


def test_unknown_or_ambiguous_variable_is_silent():
    assert value_filters("MATCH (i:Invoice) WHERE x.status = 'paid' RETURN i") == ()
    text = "MATCH (i:Invoice), (i:Order) WHERE i.status = 'paid' RETURN i"
    assert value_filters(text) == ()
    same = "MATCH (i:Invoice)-[:X]->(j) MATCH (i:Invoice) WHERE i.status = 'paid' RETURN i"
    assert one(same).owner == "Invoice"


def test_unresolved_comparison_of_same_property_poisons_it():
    text = "MATCH (i:Invoice) WHERE i.status = 'paid' OR j.status = 'open' RETURN i"
    assert value_filters(text) == ()


def test_wrapped_or_other_comparisons_are_silent():
    base = "MATCH (i:Invoice) WHERE {} RETURN i"
    for cond in (
        "toLower(i.status) = 'paid'",
        "i.status CONTAINS 'pa'",
        "i.status STARTS WITH 'pa'",
        "i.status =~ 'pa.*'",
        "i.status = 3",
        "i.status = true",
        "i.status = i.other",
        "i.status = null",
    ):
        assert value_filters(base.format(cond)) == (), cond


def test_relationship_property_filter():
    f = one("MATCH (p:Person)-[r:ASSIGNED {role: 'owner'}]->(t:Task) RETURN t")
    assert f.element == "ASSIGNED.role" and f.constants == ("owner",)
    g = one("MATCH (p)-[r:WORKS_ON]->(t) WHERE r.role = 'lead' RETURN t")
    assert g.element == "WORKS_ON.role"
    assert value_filters("MATCH (p)-[r:A|B]->(t) WHERE r.role = 'lead' RETURN t") == ()


def test_coverage_silences():
    f = ValueFilter("Invoice", "status", ("paid",), ())
    assert coverage(f, ["paid"], []) is None
    assert coverage(f, ["paid", "late"], STATUSES) is None
    assert coverage(f, ["Paid"], STATUSES) is None
    assert coverage(f, STATUSES, STATUSES) is None
    assert coverage(f, [], STATUSES) is None


def test_note_limit():
    left = tuple("abcdefghij")
    c = Coverage("T.p", ("x",), left)
    assert note(c) == "reads 1 of 11 values of T.p; leaves out a, b, c, d, e, f and 4 more"
    assert (
        note(c, limit=10) == "reads 1 of 11 values of T.p; leaves out a, b, c, d, e, f, g, h, i, j"
    )


def test_named():
    q = "How many invoices are Paid, open or overdue?"
    assert named(["paid", "open", "overdue"], q)
    assert not named(["paid", "void"], q)
    assert not named(["pa"], q)
    assert not named([], q)
