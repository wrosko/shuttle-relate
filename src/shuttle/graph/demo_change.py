"""A schema change for the demo: rename one property on every node of a label. Only ever run
on a throwaway copy of the demo graph. Names travel as parameters."""

from __future__ import annotations

import datetime as dt

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection

_RENAME = """
MATCH (n:$($label)) WHERE n[$old] IS NOT NULL
SET n[$new] = n[$old]
REMOVE n[$old]
RETURN count(n) AS changed
"""


def rename_property(conn: Connection, label: str, old: str, new: str) -> int:
    """Move `old` to `new` on every `label` node that has it; returns how many changed."""
    try:
        return conn.execute(_RENAME, {"label": label, "old": old, "new": new}).data()[0]["changed"]
    except relate.Error as exc:
        raise StoreError(f"could not rename {label}.{old}: {exc}") from None


def label_counts(conn: Connection) -> list[tuple[str, int]]:
    """How many nodes of each label a store holds, largest first."""
    statement = (
        "MATCH (n) UNWIND labels(n) AS label "
        "RETURN label, count(*) AS nodes ORDER BY nodes DESC, label"
    )
    try:
        return [(row["label"], row["nodes"]) for row in conn.execute(statement, {}).data()]
    except relate.Error as exc:
        raise StoreError(f"could not count nodes: {exc}") from None


_PAY_LARGEST = """
MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $from})
WITH c, sum(i.amount) AS owed ORDER BY owed DESC, c.name LIMIT 1
MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $from})
SET i.status = $to, i.paid_on = date($on)
RETURN c.name AS customer, count(i) AS invoices, owed
"""


def pay_largest_overdue(conn: Connection, on: str) -> dict | None:
    """A data change for the live session: the customer with the largest overdue balance pays
    every overdue invoice (`on` is the payment date, ISO). Returns who paid, how many invoices
    and how much, or None when nothing is overdue. Run on a working copy only."""
    try:
        rows = conn.execute(_PAY_LARGEST, {"from": "overdue", "to": "paid", "on": on}).data()
    except relate.Error as exc:
        raise StoreError(f"could not apply the payment: {exc}") from None
    return rows[0] if rows else None


_LARGEST_ORDERS = """
MATCH (c:Customer)-[:PLACED]->(i:Invoice)-[r:CONTAINS]->(:Product)
WHERE NOT i.Invoice STARTS WITH $cancel
WITH c, sum(r.Quantity * r.Price) AS revenue ORDER BY revenue DESC, c.CustomerID LIMIT 1
MATCH (c)-[:PLACED]->(i:Invoice)-[r:CONTAINS]->(:Product)
WHERE NOT i.Invoice STARTS WITH $cancel
WITH c, i, sum(r.Quantity * r.Price) AS value ORDER BY value DESC, i.Invoice
RETURN c.CustomerID AS customer, i.Invoice AS invoice, i.InvoiceDate AS at, value,
       COLLECT { MATCH (c)-[:PLACED]->(x:Invoice) WHERE x.Invoice STARTS WITH $cancel
                 RETURN x.InvoiceDate } AS cancelled_at
"""
# invoice numbers and cancellation numbers ("C" + digits) are one sequence
_LAST_NUMBER = """
MATCH (i:Invoice) WHERE i.Invoice =~ '[A-Z]?[0-9]+'
RETURN max(toInteger(CASE WHEN i.Invoice =~ '[0-9]+' THEN i.Invoice
                          ELSE substring(i.Invoice, 1) END)) AS n
"""
_CANCEL = """
MATCH (c:Customer {CustomerID: $customer})-[:PLACED]->(o:Invoice {Invoice: $invoice})
OPTIONAL MATCH (o)-[:SHIPPED_TO]->(k:Country)
CREATE (x:Invoice {Invoice: $number, InvoiceDate: $at})
CREATE (c)-[:PLACED]->(x)
FOREACH (_ IN CASE WHEN k IS NULL THEN [] ELSE [1] END | CREATE (x)-[:SHIPPED_TO]->(k))
WITH o, x
MATCH (o)-[r:CONTAINS]->(p:Product)
CREATE (x)-[:CONTAINS {Quantity: -r.Quantity, Price: r.Price}]->(p)
RETURN count(*) AS lines
"""


def cancel_largest_order(conn: Connection) -> dict | None:
    """A data change for the live session on the retail data: the customer with the most
    revenue cancels its most valuable order. Recorded the way the data records cancellations:
    a new invoice, its number the next one prefixed with "C", dated a day after the order, with
    every line of the order at a negative quantity. Returns the customer, both invoice numbers,
    the order's value and the lines cancelled, or None when it has no order left to cancel.
    Run on a working copy only."""
    try:
        rows = conn.execute(_LARGEST_ORDERS, {"cancel": "C"}).data()
        # an order this change cancelled before has a cancellation dated exactly a day later
        order = next(
            (r for r in rows if r["at"] + dt.timedelta(days=1) not in (r["cancelled_at"] or [])),
            None,
        )
        if order is None:
            return None
        return _cancel(conn, order)
    except relate.Error as exc:
        raise StoreError(f"could not record the cancellation: {exc}") from None


def _cancel(conn: Connection, order: dict) -> dict:
    last = conn.execute(_LAST_NUMBER, {}).data()[0]["n"] or 0
    when = order["at"] + dt.timedelta(days=1)
    params = {
        "customer": order["customer"],
        "invoice": order["invoice"],
        "number": f"C{int(last) + 1}",
        "at": when,
    }
    lines = conn.execute(_CANCEL, params).data()[0]["lines"]
    return {
        "customer": order["customer"],
        "order": order["invoice"],
        "cancellation": params["number"],
        "value": float(order["value"]),
        "lines": int(lines),
    }


_PAY_ONE = """
MATCH (i:Invoice {id: $id}) WHERE i.status <> $to
SET i.status = $to, i.paid_on = date($on)
RETURN i.id AS invoice, i.amount AS amount
"""


def pay_invoice(conn: Connection, invoice: str, on: str) -> dict | None:
    """A data change for the live session: one invoice of the company data is marked paid
    (`on` is the payment date, ISO). Returns its id and amount, or None when it is paid
    already or is not there. Run on a working copy only."""
    try:
        rows = conn.execute(_PAY_ONE, {"id": invoice, "to": "paid", "on": on}).data()
    except relate.Error as exc:
        raise StoreError(f"could not apply the payment: {exc}") from None
    return rows[0] if rows else None


_ORDER = """
MATCH (c:Customer)-[:PLACED]->(i:Invoice {Invoice: $invoice})-[r:CONTAINS]->(:Product)
RETURN c.CustomerID AS customer, i.Invoice AS invoice, i.InvoiceDate AS at,
       sum(r.Quantity * r.Price) AS value,
       COLLECT { MATCH (c)-[:PLACED]->(x:Invoice) WHERE x.Invoice STARTS WITH $cancel
                 RETURN x.InvoiceDate } AS cancelled_at
"""


def cancel_order(conn: Connection, invoice: str) -> dict | None:
    """A data change for the live session on the retail data: one order is cancelled, recorded
    as `cancel_largest_order` records it. Returns what that returns, or None when the invoice
    is itself a cancellation, was cancelled this way before, or is not there. Run on a
    working copy only."""
    if invoice.startswith("C"):
        return None
    try:
        rows = conn.execute(_ORDER, {"invoice": invoice, "cancel": "C"}).data()
        if not rows or rows[0]["at"] + dt.timedelta(days=1) in (rows[0]["cancelled_at"] or []):
            return None
        order = rows[0]
        return _cancel(conn, order)
    except relate.Error as exc:
        raise StoreError(f"could not record the cancellation: {exc}") from None
