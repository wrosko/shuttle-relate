"""The Online Retail II loader (`scripts/retail_dump.py`) on a tiny hand-written fixture: one
node per invoice, product, customer and country, one CONTAINS per row (repeats kept),
cancellations kept as published, the date window applied, and the dump loads and verifies."""

import datetime
import importlib.util
import pathlib
import sys

import relate

from shuttle.graph.dumpio import load_dump

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("retail_dump", SCRIPTS / "retail_dump.py")
retail = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retail)

D = datetime.datetime


def row(inv, code, desc, qty, when, price, cust, country="United Kingdom"):
    return dict(
        zip(retail.COLUMNS, (inv, code, desc, qty, when, price, cust, country), strict=True)
    )


def fixture() -> list[dict]:
    """As openpyxl types the sheet: invoice numbers as int or text, customer ids as int."""
    return [
        row(536365, "85123A", "WHITE HANGING HEART", 6, D(2011, 1, 3, 8, 26), 2.55, 17850),
        row(536365, "85123A", "WHITE HANGING HEART", 2, D(2011, 1, 3, 8, 26), 2.55, 17850),
        row(536365, "POST", "POSTAGE", 1, D(2011, 1, 3, 8, 26), 18.0, 17850),
        row("C536379", "85123A", "CREAM HANGING HEART", -2, D(2011, 1, 4, 9, 41), 2.55, 17850),
        row(536380, "22728", " ALARM CLOCK ", 4, D(2011, 1, 5, 10, 0), 3.75, None, "France"),
        row(536381, "22728", None, 1, D(2010, 12, 31, 23, 0), 3.75, 12583, "France"),
    ]


def test_build_records_shapes_the_graph():
    recs = retail.build_records(fixture(), D(2011, 1, 1), D(2011, 2, 1))
    nodes = [r for r in recs if "n" in r]
    rels = [r for r in recs if "r" in r]
    by_label = {}
    for n in nodes:
        by_label.setdefault(n["l"][0], []).append(n["p"])
    assert sorted(p["Invoice"] for p in by_label["Invoice"]) == ["536365", "536380", "C536379"]
    assert by_label["Invoice"][0]["InvoiceDate"] == {"$datetime": "2011-01-03T08:26:00"}
    products = {p["StockCode"]: p for p in by_label["Product"]}
    assert products["85123A"]["Description"] == "WHITE HANGING HEART"  # the most frequent text
    assert products["22728"]["Description"] == "ALARM CLOCK"
    assert products["POST"]["Description"] == "POSTAGE"
    assert by_label["Customer"] == [{"CustomerID": "17850"}]  # 12583 is outside the window
    assert sorted(p["Country"] for p in by_label["Country"]) == ["France", "United Kingdom"]
    types = sorted(r["r"][1] for r in rels)
    assert types.count("CONTAINS") == 5  # the repeated line stays a second relationship
    assert types.count("PLACED") == 2  # the invoice with no customer has none
    assert types.count("SHIPPED_TO") == 3
    quantities = sorted(r["p"]["Quantity"] for r in rels if r["r"][1] == "CONTAINS")
    assert quantities == [-2, 1, 2, 4, 6]


def test_dump_loads_and_verifies(tmp_path):
    recs = retail.build_records(fixture(), D(2011, 1, 1), D(2011, 2, 1))
    out = tmp_path / "retail.jsonl.gz"
    header = retail_write(recs, out)
    assert header["labels"] == {"Country": 2, "Customer": 1, "Invoice": 3, "Product": 3}
    store = tmp_path / "retail.rl"
    assert load_dump(out, store)["ok"]
    c = relate.connect(database=str(store), read_only=True)
    try:
        cur = c.cursor()
        cur.execute(
            "MATCH (i:Invoice)-[r:CONTAINS]->(:Product) WHERE NOT i.Invoice STARTS WITH 'C' "
            "RETURN sum(r.Quantity * r.Price) AS total"
        )
        total = cur.fetchall()[0]["total"]
    finally:
        c.close()
    assert abs(total - (8 * 2.55 + 18.0 + 4 * 3.75)) < 1e-6


def retail_write(recs, out):
    from ntsb_dump import write_dump

    return write_dump(recs, out, "retail-test")


SHIPPED = pathlib.Path(__file__).resolve().parents[1] / "data" / "retail"


def test_the_shipped_dump_loads_with_the_expected_counts(tmp_path):
    """`shuttle try --data retail` builds its store from this file: September to November
    2011, as published, cancellations included."""
    from shuttle.cli_try import DUMPS

    dump = SHIPPED.parent / DUMPS["retail"]
    assert dump.parent == SHIPPED and dump.stat().st_size < 1_300_000
    store = tmp_path / "retail.rl"
    result = load_dump(dump, store)
    assert result["ok"]
    header = result["header"]
    assert (header["nodes"], header["rels"]) == (14_608, 211_532)
    assert header["labels"] == {"Country": 30, "Customer": 2872, "Invoice": 8426, "Product": 3280}
    assert header["types"] == {"CONTAINS": 195_679, "PLACED": 7427, "SHIPPED_TO": 8426}
    c = relate.connect(database=str(store), read_only=True)
    try:
        first, last = (
            c.execute("MATCH (i:Invoice) RETURN min(i.InvoiceDate) AS a, max(i.InvoiceDate) AS b")
            .data()[0]
            .values()
        )
        cancelled = c.execute(
            "MATCH (i:Invoice) WHERE i.Invoice STARTS WITH 'C' RETURN count(i) AS n"
        ).data()[0]["n"]
        top = c.execute(
            "MATCH (c:Customer)-[:PLACED]->(i:Invoice)-[r:CONTAINS]->(:Product) "
            "WHERE NOT i.Invoice STARTS WITH 'C' "
            "RETURN c.CustomerID AS c, sum(r.Quantity * r.Price) AS revenue "
            "ORDER BY revenue DESC LIMIT 1"
        ).data()[0]
    finally:
        c.close()
    assert first >= D(2011, 9, 1) and last < D(2011, 12, 1)
    assert cancelled == 1136
    assert top["c"] == "18102" and abs(top["revenue"] - 117_634.53) < 0.01


def test_the_shipped_dumps_of_shuttle_try_verify():
    """Every data set `shuttle try --data` offers is in the repository and matches its own
    header (a dry-run load: parsed and fingerprinted, nothing written)."""
    from shuttle.cli_try import DUMPS

    for name, path in DUMPS.items():
        result = load_dump(SHIPPED.parent / path, None, dry_run=True)
        assert result["ok"], name
