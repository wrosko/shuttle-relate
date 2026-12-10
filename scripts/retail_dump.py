"""Turn the UCI "Online Retail II" workbook (`online_retail_II.xlsx`) into a Relate graph dump.

    uv run --with openpyxl==3.1.5 python scripts/retail_dump.py \
        --xlsx raw/online_retail_II.xlsx --name retail \
        --out data/retail/retail-2011-sep-nov.jsonl.gz
    uv run shuttle try --data retail

The workbook is the real transaction log of a UK online gift wholesaler, 2009-12 to 2011-12
(Chen, 2012; CC BY 4.0; https://doi.org/10.24432/C5CG6D). One row per invoice line:
Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID, Country.

What it keeps, for the rows of one sheet whose InvoiceDate falls in [--start, --end):

    (:Invoice {Invoice, InvoiceDate})       one per invoice number, as published: a number
                                            starting with "C" is a cancellation, "A" a bad-debt
                                            adjustment
    (:Product {StockCode, Description})     one per stock code; Description is the code's most
                                            frequent non-empty text. Non-product codes (POST,
                                            DOT, M, D, BANK CHARGES, ...) are kept as they are
    (:Customer {CustomerID})                one per customer number; rows without one have none
    (:Country {Country})

    (:Invoice)-[:CONTAINS {Quantity, Price}]->(:Product)   one per row, so repeated lines stay
    (:Customer)-[:PLACED]->(:Invoice)
    (:Invoice)-[:SHIPPED_TO]->(:Country)                    the row's Country

Nothing is cleaned beyond that: cancellations, negative quantities, zero prices, postage and
manual adjustments stay, because working out what they mean is part of answering. The workbook
is read with `openpyxl` (not a shuttle dependency; `uv run --with` adds it for one run). Values
are data: nothing from the file is executed. No model calls. The transform (`build_records`) is
a pure function, tested on a tiny fixture.
"""

from __future__ import annotations

import argparse
import datetime
import pathlib
import sys
from collections import Counter
from collections.abc import Iterable

COLUMNS = (
    "Invoice",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "Price",
    "Customer ID",
    "Country",
)
SHEET = "Year 2010-2011"


def _text(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def build_records(
    rows: Iterable[dict], start: datetime.datetime, end: datetime.datetime
) -> list[dict]:
    """Dump records (`relate-graph-dump` v1, header excluded) for the rows dated in [start, end).

    A row maps the workbook's column names to values as openpyxl typed them."""
    kept = [r for r in rows if r.get("InvoiceDate") and start <= r["InvoiceDate"] < end]
    invoices: dict[str, dict] = {}
    products: dict[str, Counter] = {}
    customers: set[str] = set()
    countries: set[str] = set()
    for r in kept:
        inv, code = _text(r["Invoice"]), _text(r["StockCode"])
        cust, country = r.get("Customer ID"), _text(r.get("Country"))
        if inv is None or code is None:
            raise ValueError(f"row without Invoice or StockCode: {r}")
        cust = None if cust is None else str(int(cust))
        invoices.setdefault(inv, {"InvoiceDate": r["InvoiceDate"], "c": cust, "k": country})
        products.setdefault(code, Counter())
        if _text(r.get("Description")):
            products[code][_text(r["Description"])] += 1
        if cust:
            customers.add(cust)
        if country:
            countries.add(country)
    records: list[dict] = []
    ids: dict[tuple[str, str], int] = {}

    def node(label: str, key: str, props: dict) -> None:
        ids[(label, key)] = len(records)
        records.append({"n": len(records), "l": [label], "p": dict(sorted(props.items()))})

    for inv in sorted(invoices):
        when = invoices[inv]["InvoiceDate"]
        node("Invoice", inv, {"Invoice": inv, "InvoiceDate": {"$datetime": when.isoformat()}})
    for code in sorted(products):
        props = {"StockCode": code}
        if products[code]:
            # most frequent text; ties go to the alphabetically first, so runs are identical
            props["Description"] = min(products[code].items(), key=lambda kv: (-kv[1], kv[0]))[0]
        node("Product", code, props)
    for cust in sorted(customers, key=int):
        node("Customer", cust, {"CustomerID": cust})
    for country in sorted(countries):
        node("Country", country, {"Country": country})
    for inv in sorted(invoices):
        i = ids[("Invoice", inv)]
        if invoices[inv]["c"]:
            records.append({"r": [ids[("Customer", invoices[inv]["c"])], "PLACED", i], "p": {}})
        if invoices[inv]["k"]:
            records.append({"r": [i, "SHIPPED_TO", ids[("Country", invoices[inv]["k"])]], "p": {}})
    for r in kept:
        a, b = ids[("Invoice", _text(r["Invoice"]))], ids[("Product", _text(r["StockCode"]))]
        price = float(f"{float(r['Price']):.7g}")
        records.append(
            {"r": [a, "CONTAINS", b], "p": {"Price": price, "Quantity": int(r["Quantity"])}}
        )
    return records


def read_xlsx(path: pathlib.Path, sheet: str) -> list[dict]:
    from openpyxl import load_workbook  # only for this script: `uv run --with openpyxl`

    wb = load_workbook(str(path), read_only=True)
    it = wb[sheet].iter_rows(values_only=True)
    header = tuple(next(it))
    if header != COLUMNS:
        raise ValueError(f"{sheet}: unexpected columns {header}")
    return [dict(zip(COLUMNS, row, strict=True)) for row in it]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--xlsx", required=True, help="online_retail_II.xlsx from the UCI repository")
    p.add_argument("--sheet", default=SHEET, help=f"the sheet to read (default: {SHEET})")
    p.add_argument("--start", default="2011-09-01", help="first InvoiceDate kept (inclusive)")
    p.add_argument("--end", default="2011-12-01", help="InvoiceDate kept before this day")
    p.add_argument("--out", required=True, help="the dump to write (.jsonl.gz)")
    p.add_argument("--name", default="", help="graph name in the header (default: file stem)")
    p.add_argument("--dry-run", action="store_true", help="read and count; write nothing")
    args = p.parse_args(argv)
    start = datetime.datetime.fromisoformat(args.start)
    end = datetime.datetime.fromisoformat(args.end)
    records = build_records(read_xlsx(pathlib.Path(args.xlsx), args.sheet), start, end)
    nodes = sum(1 for r in records if "n" in r)
    print(f"{nodes} nodes, {len(records) - nodes} relationships for {args.start} to {args.end}")
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from ntsb_dump import write_dump  # the same verified, byte-stable writer

    out = pathlib.Path(args.out)
    header = write_dump(records, out, args.name or out.name.split(".")[0])
    print(f"wrote {out} ({out.stat().st_size} bytes): {header['labels']} {header['types']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
