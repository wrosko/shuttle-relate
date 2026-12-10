"""Single records of a data store (`shuttle.graph.records`), the one-record data changes of the
live page (`demo_change.pay_invoice` / `cancel_order`, `tours.EDITS`) and `shuttle store
query`. Stores are built in tmp_path."""

import json

import pytest
import relate

from shuttle.cli import main
from shuttle.errors import StoreError
from shuttle.graph import demo_change, records
from shuttle.graph.store import connect
from shuttle.session.tours import EDITS

SHOP = """
CREATE (a:Customer {id: 'C1', name: 'Acme', segment: 'SMB'}),
       (b:Customer {id: 'C2', name: 'Birch', segment: 'SMB'}),
       (z:Customer {id: 'C3', name: 'Zenith', segment: 'Enterprise'}),
       (a)-[:HAS_INVOICE]->(:Invoice {id: 'I1', amount: 100.0, status: 'overdue'}),
       (a)-[:HAS_INVOICE]->(:Invoice {id: 'I2', amount: 50.0, status: 'paid'}),
       (b)-[:HAS_INVOICE]->(:Invoice {id: 'I3', amount: 30.0, status: 'overdue'}),
       (a)-[:OWNS]->(:Note {id: 'N1', amount: 7.0})
"""
LABELS, TYPES = ["Customer", "Invoice"], ["HAS_INVOICE"]


@pytest.fixture
def shop(tmp_path):
    conn = connect(tmp_path / "shop.rl", read_only=False, create=True)
    conn.execute(SHOP, {})
    yield conn
    conn.close()


def count(conn, statement):
    return conn.execute(statement, {}).data()[0]["n"]


# ------------------------------------------------------------------------------ naming a record


def test_the_key_of_a_record_is_its_id_number_or_name_in_that_order():
    assert records.key_of({"name": "Acme", "id": "C1", "number": 7}) == "id"
    assert records.key_of({"name": "Acme", "Number": 7}) == "Number"
    assert records.key_of({"title": "T", "name": "N"}) == "name"
    # a field named as the label comes before a name
    assert records.key_of({"Invoice": "500001", "name": "x"}, label="Invoice") == "Invoice"
    assert records.key_of({"CustomerID": "101", "Country": "NL"}) == "CustomerID"
    assert records.key_of({"StockCode": "85123A", "Description": "HEART"}) == "StockCode"
    assert records.key_of({"b": 1, "a": 2}) == "a"  # else the first field by name
    assert records.key_of({}) == ""


def test_the_fields_shown_beside_a_key_are_asked_ones_then_a_state_an_amount_a_date():
    record = {"id": "I1", "amount": 9.5, "status": "paid", "due_on": "2025-01-01", "memo": "x"}
    assert records.shown(record) == ["status", "amount"]
    assert records.shown(record, limit=3) == ["status", "amount", "due_on"]
    assert records.shown(record, first=["memo", "absent", "id"]) == ["memo", "status"]
    # a bool is not an amount
    assert records.shown({"id": 1, "active": True, "name": "x"}) == ["name", "active"]
    assert records.shown({"id": 1}) == []


def test_a_card_is_a_record_as_the_page_shows_it():
    record = {"id": "I1", "amount": 9.5, "status": "paid"}
    assert records.card(record, label="Invoice") == {
        "label": "Invoice",
        "key": "id",
        "id": "I1",
        "fields": [["status", "paid"], ["amount", 9.5]],
        "all": record,
    }
    assert records.card(record, ["amount"])["fields"][0] == ["amount", 9.5]


def test_literals_are_the_quoted_values_and_the_text_and_number_parameters_of_a_query():
    text = "MATCH (c {name: 'O\\'Brien'}) WHERE c.tier = 'gold' AND c.n > $n RETURN c"
    params = {"n": 3, "who": "ada", "on": True, "score": 1.5, "many": ["a"]}
    assert records.literals(text, params) == ["O'Brien", "gold", 3, "ada"]
    assert records.literals("MATCH (n) RETURN n", {}) == []


# ------------------------------------------------------------------------------ reading records


def test_a_sample_of_a_label_counts_it_and_shows_its_first_records(shop):
    found = records.sample(shop, "Customer", limit=2)
    assert found["label"] == "Customer" and found["count"] == 3
    assert len(found["records"]) == 2
    first = found["records"][0]
    assert first["key"] == "id" and first["label"] == "Customer"
    assert {r["id"] for r in found["records"]} <= {"C1", "C2", "C3"}
    assert records.sample(shop, "Nothing") == {"label": "Nothing", "count": 0, "records": []}


def test_a_row_that_names_one_record_opens_to_the_records_of_the_last_other_label(shop):
    found = records.behind(shop, ["Acme", 150.0], LABELS, TYPES)
    assert found["kind"] == "one" and found["label"] == "Customer"
    assert found["record"]["id"] == "C1" and found["record"]["fields"][0] == ["name", "Acme"]
    assert found["of"] == "Invoice" and found["count"] == 2 and not found["capped"]
    assert sorted(r["id"] for r in found["records"]) == ["I1", "I2"]
    assert found["narrowed"] is None
    # the invoices' amounts add up to the 150 in the row
    assert found["sum"]["field"] == "amount"
    assert found["sum"]["value"] == pytest.approx(150.0)
    # only the given relationship types are followed: the note Acme owns is not reached
    assert all(r["label"] == "Invoice" for r in found["records"])


def test_a_value_the_query_compares_with_narrows_the_records_behind_a_row(shop):
    found = records.behind(shop, ["Acme", 100.0], LABELS, TYPES, query_values=["overdue"])
    assert found["kind"] == "one" and found["count"] == 1
    assert found["narrowed"] == {"field": "status", "value": "overdue"}
    assert [r["id"] for r in found["records"]] == ["I1"]
    assert found["records"][0]["fields"][0] == ["status", "overdue"]  # the narrowing field first
    assert found["sum"]["field"] == "amount"
    assert found["sum"]["value"] == pytest.approx(100.0)
    # a query value the row itself holds narrows nothing
    same = records.behind(shop, ["Acme"], LABELS, TYPES, query_values=["Acme"])
    assert same["narrowed"] is None and same["count"] == 2
    # no number in the row: no sum is claimed
    assert records.behind(shop, ["Acme"], LABELS, TYPES)["sum"] is None


def test_the_records_shown_behind_a_row_are_capped_by_the_limit(shop):
    found = records.behind(shop, ["Acme"], LABELS, TYPES, limit=1)
    assert found["count"] == 2 and len(found["records"]) == 1


def test_a_preferred_label_is_opened_when_the_query_names_it(shop):
    labels, types = ["Customer", "Invoice", "Note"], ["HAS_INVOICE", "OWNS"]
    last = records.behind(shop, ["Acme"], labels, types)
    assert last["of"] == "Note" and [r["id"] for r in last["records"]] == ["N1"]
    preferred = records.behind(shop, ["Acme"], labels, types, prefer="Invoice")
    assert preferred["of"] == "Invoice" and preferred["count"] == 2
    # a preferred label the query does not name is not used
    assert records.behind(shop, ["Acme"], labels, types, prefer="Product")["of"] == "Note"


def test_a_row_with_one_record_and_no_other_label_or_type_opens_to_nothing_more(shop):
    alone = records.behind(shop, ["Zenith"], ["Customer"], TYPES)
    assert alone["kind"] == "one" and alone["record"]["id"] == "C3"
    assert alone["records"] == [] and alone["count"] == 0 and alone["of"] == "Customer"
    untyped = records.behind(shop, ["Zenith"], LABELS, [])
    assert untyped["kind"] == "one" and untyped["records"] == []
    # a record with nothing behind it says so
    empty = records.behind(shop, ["Zenith"], LABELS, TYPES)
    assert empty["count"] == 0 and empty["records"] == [] and empty["sum"] is None


def test_a_row_whose_value_several_records_hold_is_a_group(shop):
    found = records.behind(shop, ["SMB", 2], LABELS, TYPES)
    assert found["kind"] == "group" and found["label"] == "Customer"
    assert found["field"] == "segment" and found["value"] == "SMB" and found["count"] == 2
    assert sorted(r["id"] for r in found["records"]) == ["C1", "C2"]
    assert all(r["fields"][0] == ["segment", "SMB"] for r in found["records"])


def test_a_row_that_names_nothing_claims_nothing(shop):
    assert records.behind(shop, ["nobody", 3], LABELS, TYPES) == {"kind": "none"}
    # no text or whole-number values: nothing is looked up
    assert records.behind(shop, [150.0, True, None, ""], LABELS, TYPES) == {"kind": "none"}
    assert records.behind(shop, [], LABELS, TYPES) == {"kind": "none"}


def test_read_returns_columns_rows_up_to_the_cap_and_whether_there_were_more(shop):
    query = "MATCH (i:Invoice) RETURN i.id AS id, i.amount AS amount ORDER BY id"
    columns, rows, more = records.read(shop, query, {})
    assert columns == ["id", "amount"] and rows == [["I1", 100.0], ["I2", 50.0], ["I3", 30.0]]
    assert not more
    assert records.read(shop, query, {}, cap=2) == (columns, rows[:2], True)
    assert records.read(shop, query, {}, cap=3)[2] is False
    by = "MATCH (i:Invoice {status: $s}) RETURN i.id AS id ORDER BY id"
    assert records.read(shop, by, {"s": "overdue"})[1] == [["I1"], ["I3"]]


def test_read_refuses_a_write_before_it_runs(shop):
    before = count(shop, "MATCH (n) RETURN count(n) AS n")
    for write in (
        "CREATE (:Invoice {id: 'I9'})",
        "MATCH (i:Invoice) SET i.status = 'void' RETURN i.id",
        "MATCH (i:Invoice) DETACH DELETE i",
    ):
        with pytest.raises(StoreError, match="refusing to run"):
            records.read(shop, write, {})
    assert count(shop, "MATCH (n) RETURN count(n) AS n") == before
    assert count(shop, "MATCH (i:Invoice {status: 'void'}) RETURN count(i) AS n") == 0
    with pytest.raises(StoreError):
        records.read(shop, "MATCH (n RETURN n", {})


def test_set_fields_changes_the_records_with_a_value_and_says_how_many(shop):
    assert records.set_fields(shop, "Invoice", "status", "overdue", {"status": "paid"}) == 2
    assert count(shop, "MATCH (i:Invoice {status: 'paid'}) RETURN count(i) AS n") == 3
    assert records.set_fields(shop, "Invoice", "id", "I1", {"memo": "late"}) == 1
    record = shop.execute("MATCH (i:Invoice {id: 'I1'}) RETURN properties(i) AS r", {}).data()
    assert record[0]["r"] == {"id": "I1", "amount": 100.0, "status": "paid", "memo": "late"}
    assert records.set_fields(shop, "Invoice", "id", "nope", {"memo": "x"}) == 0


# ------------------------------------------------------------------------------ one-record edits

COMPANY = """
CREATE (a:Customer {name: 'Acme'})-[:HAS_SUBSCRIPTION]->(s:Subscription),
       (s)-[:HAS_INVOICE]->(:Invoice {id: 'INV-1', status: 'overdue', amount: 300.0}),
       (s)-[:HAS_INVOICE]->(:Invoice {id: 'INV-2', status: 'paid', amount: 900.0,
                                      paid_on: date('2025-01-02')})
"""
RETAIL = """
CREATE (a:Customer {CustomerID: '101'}), (b:Customer {CustomerID: '102'}),
       (nl:Country {Country: 'Netherlands'}),
       (p:Product {StockCode: '85123A'}), (q:Product {StockCode: 'POST'}),
       (i1:Invoice {Invoice: '500001', InvoiceDate: datetime('2011-09-01T10:00:00')}),
       (i2:Invoice {Invoice: '500002', InvoiceDate: datetime('2011-09-02T10:00:00')}),
       (c1:Invoice {Invoice: 'C500003', InvoiceDate: datetime('2011-09-05T10:00:00')}),
       (a)-[:PLACED]->(i1), (a)-[:PLACED]->(i2), (b)-[:PLACED]->(c1),
       (i1)-[:SHIPPED_TO]->(nl),
       (i1)-[:CONTAINS {Quantity: 100, Price: 2.5}]->(p),
       (i1)-[:CONTAINS {Quantity: 1, Price: 18.0}]->(q),
       (i2)-[:CONTAINS {Quantity: 10, Price: 2.5}]->(p),
       (c1)-[:CONTAINS {Quantity: -3, Price: 2.5}]->(p)
"""


@pytest.fixture
def company(tmp_path):
    conn = connect(tmp_path / "company.rl", read_only=False, create=True)
    conn.execute(COMPANY, {})
    yield conn
    conn.close()


@pytest.fixture
def retail(tmp_path):
    conn = connect(tmp_path / "retail.rl", read_only=False, create=True)
    conn.execute(RETAIL, {})
    yield conn
    conn.close()


def test_pay_invoice_marks_one_invoice_paid_once(company):
    paid = demo_change.pay_invoice(company, "INV-1", "2025-03-04")
    assert paid["invoice"] == "INV-1" and paid["amount"] == pytest.approx(300.0)
    row = company.execute(
        "MATCH (i:Invoice {id: 'INV-1'}) RETURN i.status AS s, toString(i.paid_on) AS on", {}
    ).data()[0]
    assert row == {"s": "paid", "on": "2025-03-04"}
    assert demo_change.pay_invoice(company, "INV-1", "2025-03-05") is None  # paid already
    assert demo_change.pay_invoice(company, "INV-2", "2025-03-05") is None
    assert demo_change.pay_invoice(company, "INV-404", "2025-03-05") is None
    # the invoice paid before keeps its own date
    on = company.execute("MATCH (i:Invoice {id: 'INV-2'}) RETURN toString(i.paid_on) AS on", {})
    assert on.data()[0]["on"] == "2025-01-02"


def test_cancel_order_records_one_cancellation_as_the_data_records_them(retail):
    done = demo_change.cancel_order(retail, "500001")
    assert done is not None
    assert done["customer"] == "101" and done["order"] == "500001"
    assert done["cancellation"] == "C500004"  # the next number of the one sequence
    assert done["value"] == pytest.approx(268.0) and done["lines"] == 2
    lines = retail.execute(
        "MATCH (c:Customer {CustomerID: '101'})-[:PLACED]->(x:Invoice {Invoice: 'C500004'})"
        "-[r:CONTAINS]->(p:Product), (x)-[:SHIPPED_TO]->(k:Country) "
        "RETURN p.StockCode AS code, r.Quantity AS q, k.Country AS country, "
        "toString(x.InvoiceDate) AS at ORDER BY code",
        {},
    ).data()
    assert [(r["code"], r["q"], r["country"]) for r in lines] == [
        ("85123A", -100, "Netherlands"),
        ("POST", -1, "Netherlands"),
    ]
    assert lines[0]["at"].startswith("2011-09-02T10:00")  # a day after the order
    # a second time, it is not cancelled again
    assert demo_change.cancel_order(retail, "500001") is None
    invoices = "MATCH (i:Invoice) RETURN count(i) AS n"
    assert count(retail, invoices) == 4
    # an order with no ship-to country is still cancelled, under the next number
    other = demo_change.cancel_order(retail, "500002")
    assert other["cancellation"] == "C500005" and other["lines"] == 1
    # a cancellation invoice and an unknown invoice are not orders
    assert demo_change.cancel_order(retail, "C500003") is None
    assert demo_change.cancel_order(retail, "999999") is None
    assert count(retail, invoices) == 5


def test_the_largest_order_cancellation_still_works_through_the_shared_cancel(retail):
    done = demo_change.cancel_largest_order(retail)
    assert done["order"] == "500001" and done["cancellation"] == "C500004"
    assert done["lines"] == 2
    # once the one-order edit has cancelled the other order, the largest-order change finds none
    assert demo_change.cancel_order(retail, "500002")["cancellation"] == "C500005"
    assert demo_change.cancel_largest_order(retail) is None


def test_the_page_edits_say_what_they_did_or_nothing(company, retail):
    said = EDITS["pay_invoice"](company, "INV-1")
    assert said == "INV-1 marked paid (300.00)"
    assert EDITS["pay_invoice"](company, "INV-1") == ""
    said = EDITS["cancel_order"](retail, "500001")
    assert said == "order 500001 cancelled (268.00), as C500004"
    assert EDITS["cancel_order"](retail, "500001") == ""
    assert EDITS["cancel_order"](retail, "C500003") == ""


# ------------------------------------------------------------------------------ store query


@pytest.fixture
def shop_path(tmp_path):
    path = tmp_path / "shop.rl"
    conn = relate.connect(database=str(path))
    conn.execute(SHOP, {})
    conn.close()
    return path


def test_store_query_prints_a_header_rows_as_json_and_a_count(shop_path, capsys):
    query = "MATCH (i:Invoice) RETURN i.id AS id, i.amount AS amount ORDER BY id"
    assert main(["store", "query", str(shop_path), query]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["id\tamount", '"I1"\t100.0', '"I2"\t50.0', '"I3"\t30.0', "(3 rows)"]
    by = "MATCH (c:Customer {name: $name}) RETURN c.id AS id, c.segment AS segment"
    assert main(["store", "query", str(shop_path), by, "--params", '{"name": "Acme"}']) == 0
    assert capsys.readouterr().out.splitlines() == ["id\tsegment", '"C1"\t"SMB"', "(1 row)"]
    none = "MATCH (c:Customer {name: 'nobody'}) RETURN c.id AS id"
    assert main(["store", "query", str(shop_path), none]) == 0
    assert capsys.readouterr().out.splitlines() == ["id", "(0 rows)"]
    record = "MATCH (i:Invoice {id: 'I1'}) RETURN properties(i) AS record, null AS nothing"
    assert main(["store", "query", str(shop_path), record]) == 0
    header, row, _ = capsys.readouterr().out.splitlines()
    assert header == "record\tnothing"
    value, nothing = row.split("\t")
    assert json.loads(value) == {"id": "I1", "amount": 100.0, "status": "overdue"}
    assert nothing == "null"


def test_store_query_refuses_a_write_and_bad_params_in_one_line(shop_path, tmp_path, capsys):
    before = shop_path.read_bytes()
    assert main(["store", "query", str(shop_path), "CREATE (:Invoice {id: 'I9'})"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("shuttle: refusing to run")
    assert len(captured.err.strip().splitlines()) == 1
    conn = relate.connect(database=str(shop_path), read_only=True)
    try:
        assert count(conn, "MATCH (i:Invoice) RETURN count(i) AS n") == 3
    finally:
        conn.close()
    assert shop_path.read_bytes() == before
    query = "MATCH (n) RETURN count(n) AS n"
    for params in ("[1, 2]", "not json", '"text"'):
        assert main(["store", "query", str(shop_path), query, "--params", params]) == 2
        assert capsys.readouterr().err == "shuttle: --params must be a JSON object\n"
    assert main(["store", "query", str(tmp_path / "absent.rl"), query]) == 2
    assert "store not found" in capsys.readouterr().err


def test_a_read_again_after_a_change_keeps_the_filter_it_had(shop):
    # nothing overdue is left for this value: the filter stays, and the list is empty
    kept = records.behind(shop, ["Acme"], LABELS, TYPES, keep=("status", "no such state"))
    assert kept["narrowed"] == {"field": "status", "value": "no such state"}
    assert kept["count"] == 0 and kept["records"] == []
    again = records.behind(shop, ["Acme"], LABELS, TYPES, keep=("status", "overdue"))
    assert again["count"] == 1 and [r["id"] for r in again["records"]] == ["I1"]


def test_filters_are_the_equalities_a_query_states_with_parameters_filled_in():
    text = (
        "MATCH (c:Customer {segment: $seg})-[:HAS_SUBSCRIPTION]->(:Subscription)"
        "-[:HAS_INVOICE]->(i:Invoice {status: 'overdue'}) WHERE c.region = $r AND i.amount > 5 "
        "AND x.other = 1 RETURN count(i)"
    )
    found = records.filters(text, {"seg": "Enterprise", "r": "EU"})
    assert found == [
        ("Customer.segment", "Enterprise"),
        ("Invoice.status", "overdue"),
        ("Customer.region", "EU"),
    ]  # a comparison that is no equality, and a variable with no label, are left out
    assert records.filters("MATCH (c:Customer {tier: $t}) RETURN c", {}) == []  # no value known
