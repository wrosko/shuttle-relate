"""The suggested steps of the live session, for the data sets shipped with the repository.

A tour is data: questions that were checked to work live on that data set (how, and how
often, is in docs/live-demo.md), in an order that tells one thread. Nothing in the session
depends on a tour; any Relate store works without one.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from shuttle.graph import demo_change
from shuttle.session.model import Change, Edit, Tour, TourStep
from shuttle.session.narrate import value

COMPANY = Tour(
    data="company",
    about="a synthetic software company: customers, subscriptions, invoices, support tickets, "
    "services, incidents, people (5,098 nodes)",
    steps=(
        TourStep(
            "ask",
            "Which customers have overdue invoices, and how much does each owe?",
            "support-agent",
            "The memory is empty, so the agent works the query out and teaches it to the memory.",
            caption="Empty memory: the agent works it out.",
            shows="A question worked out for the first time",
        ),
        TourStep(
            "ask",
            "Who owes us money on overdue invoices?",
            "finance-agent",
            "Another agent, other words. It should come from memory, without writing a query.",
            caption="Another agent, other words.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "why",
            look_for="The path in the memory graph from that answer to the stored query, the "
            "checks that let it be served and the fields it reads.",
            caption="How the memory found and served it.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "ask",
            "What is the overdue balance of the enterprise accounts?",
            "finance-agent",
            '"Enterprise" is a customer segment and also a plan tier in this data. The agent '
            "picks one reading and teaches it.",
            caption="Enterprise: a segment, and a plan tier.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "ask",
            "How much overdue money do enterprise accounts owe us?",
            "ops-agent",
            "A third agent gets the stored reading from memory, right or wrong.",
            caption="A third agent gets the stored reading.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "correct",
            who="you",
            look_for="A person says the other reading was meant (the session takes whichever "
            "reading the agent did not store). One correction: the stored query is replaced, "
            "and every answer that used it is listed and run again. No answer is deleted.",
            label="Correct it: the other reading of enterprise",
            when=(
                (
                    "plan_tier",
                    "enterprise means the customer segment (Customer.segment = 'Enterprise'), "
                    "not the plan tier",
                ),
                (
                    "segment",
                    "enterprise means the plan tier (Customer.plan_tier = 'enterprise'), not "
                    "the customer segment",
                ),
            ),
            caption="A person says the other reading was meant.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "ask",
            "What do the overdue invoices have in common? Split the overdue amount by customer "
            "segment and by billing cycle, and name the customer with the largest overdue "
            "balance.",
            "finance-agent",
            "This takes several queries. The conclusion is kept with the steps that led to it.",
            caption="Several queries, kept as one conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "ask",
            "Where is the overdue money concentrated?",
            "ops-agent",
            "A later agent finds that conclusion, with its steps, checked against the data now.",
            caption="A later agent finds that conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "change",
            look_for="The data changes under the memory: the largest debtor pays. The memory "
            "is not told.",
            label="The largest debtor pays",
            caption="The largest debtor pays, behind memory's back.",
            shows="The data changes under a stored conclusion",
        ),
        TourStep(
            "ask",
            "Where is the overdue money concentrated?",
            "support-agent",
            "The stored conclusion is flagged as changed instead of being repeated; the agent "
            "runs its steps again and stores the new one.",
            caption="The conclusion is flagged, then redone.",
            shows="The data changes under a stored conclusion",
        ),
    ),
    title="the company's data",
    edit=Edit("pay_invoice", "Invoice", "Mark paid", field="status", done="paid"),
    change=Change(
        "pay_largest_overdue",
        "the customer with the largest overdue balance pays all of its overdue invoices",
    ),
    more=(
        "Which services had the most incidents?",
        "How many customers are on each plan tier?",
        "Which team owns the most services?",
    ),
    watch=(
        (
            "A question worked out for the first time",
            "The data lights up. New nodes land in memory.",
        ),
        (
            "The same question in other words, by another agent",
            "Other words. The stored query answers.",
        ),
        (
            "A word with two readings, and one correction",
            "One stored query is replaced. Its answers rerun.",
        ),
        ("An investigation kept as a conclusion", "Several queries become one stored conclusion."),
        (
            "The data changes under a stored conclusion",
            "The data changes. The stored conclusion is flagged.",
        ),
    ),
)

NTSB = Tour(
    data="ntsb",
    about="one year (2022) of the US NTSB aviation accident database, as published: 1,687 "
    "events, cryptic column names such as ev_highest_injury and far_part (18,579 nodes)",
    steps=(
        TourStep(
            "ask",
            "How many accidents in 2022 were fatal?",
            "analyst-a",
            "The memory is empty. The agent has to find which coded columns mean this "
            "(ev_type, ev_highest_injury), then teaches the query to the memory.",
            caption="The memory is empty.",
            shows="A question worked out for the first time",
        ),
        TourStep(
            "ask",
            "How many fatal accidents were there in 2022?",
            "analyst-b",
            "Another agent, other words. It should come from memory, without reading the "
            "schema again.",
            caption="Another agent, other words.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "why",
            look_for="The path in the memory graph from that answer to the stored query, the "
            "checks that let it be served and the columns it reads.",
            caption="How the memory found and served it.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "ask",
            "Which aircraft makes had the most fatal accidents, and in which phase of flight "
            "did those happen? Look at the top three makes.",
            "analyst-b",
            "This takes several queries. The conclusion is kept with the steps that led to it.",
            caption="Several queries, kept as one conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "ask",
            "Which makes are behind most fatal accidents?",
            "analyst-c",
            "A later agent finds that conclusion, with its steps, checked against the data now.",
            caption="A later agent finds that conclusion.",
            shows="An investigation kept as a conclusion",
        ),
    ),
    title="the NTSB data",
    more=(
        "Which states had the most accidents in 2022?",
        "How many accidents happened in each month of 2022?",
        "Which aircraft makes appear most often?",
    ),
    watch=(
        (
            "A question worked out for the first time",
            "The data lights up. New nodes land in memory.",
        ),
        (
            "The same question in other words, by another agent",
            "Other words. The stored query answers.",
        ),
        ("An investigation kept as a conclusion", "Several queries become one stored conclusion."),
    ),
)

NOT_MERCHANDISE = "POST, DOT, M, D, C2, BANK CHARGES and AMAZONFEE"
BEST_SELLING = (
    "best-selling means revenue (Quantity times Price), with cancelled invoices (Invoice "
    "numbers that start with C) left out and merchandise only: leave out the non-product stock "
    f"codes {NOT_MERCHANDISE}"
)

RETAIL = Tour(
    data="retail",
    about="three months (September to November 2011) of a real UK online gift wholesaler's "
    "invoices (UCI Online Retail II), cancellations kept as published (14,608 nodes)",
    steps=(
        TourStep(
            "ask",
            "Who were our top 5 customers by revenue?",
            "sales-a",
            "The memory is empty, so the agent works the query out and teaches it to the memory.",
            caption="Empty memory: the agent works it out.",
            shows="A question worked out for the first time",
        ),
        TourStep(
            "ask",
            "Which five customers spent the most with us?",
            "sales-b",
            "Another agent, other words. It should come from memory, without writing a query.",
            caption="Another agent, other words.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "why",
            look_for="The path in the memory graph from that answer to the stored query, the "
            "checks that let it be served and the fields it reads.",
            caption="How the memory found and served it.",
            shows="The same question in other words, by another agent",
        ),
        TourStep(
            "ask",
            "What were our best-selling products?",
            "merch-a",
            '"Best-selling" can mean units or money, and the data holds cancellations and '
            "stock codes that are not products. The agent picks one reading and teaches it.",
            caption="Best-selling: units or money?",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "ask",
            "What are our top-selling products?",
            "merch-b",
            "A second agent gets the stored reading from memory, right or wrong.",
            caption="A second agent gets the stored reading.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "correct",
            who="you",
            look_for="A person says what best-selling means here: revenue, without "
            "cancellations, merchandise only. The stored query is replaced, and every answer "
            "that used it is listed and run again. No answer is deleted.",
            when=(("", BEST_SELLING),),
            label="Correct it: best-selling means revenue",
            caption="Best-selling means revenue, merchandise only.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "ask",
            "Which products bring in the most revenue?",
            "merch-c",
            "A third agent, other words. It should get the corrected query from memory.",
            caption="A third agent, other words.",
            shows="A word with two readings, and one correction",
        ),
        TourStep(
            "ask",
            "For our top 5 customers by revenue: what share of their invoices were cancelled, "
            "which country is each in, which products do they cancel most, and which of them "
            "is the biggest cancellation risk?",
            "risk-a",
            "This takes several queries. The conclusion is kept with the steps that led to it.",
            caption="Several queries, kept as one conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "ask",
            "Which big customers cancel most?",
            "risk-b",
            "A later agent finds that conclusion, with its steps, checked against the data now.",
            caption="A later agent finds that conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "change",
            look_for="The data changes under the memory: the top customer cancels its largest "
            "order. The memory is not told.",
            label="The top customer cancels an order",
            caption="The top customer cancels its largest order.",
            shows="The data changes under a stored conclusion",
        ),
        TourStep(
            "ask",
            "Which big customers cancel most?",
            "risk-c",
            "The stored conclusion is flagged as changed instead of being repeated; the agent "
            "runs its steps again and stores the new one.",
            caption="The conclusion is flagged, then redone.",
            shows="The data changes under a stored conclusion",
        ),
    ),
    title="the retail data",
    edit=Edit("cancel_order", "Invoice", "Cancel order", done="cancelled", prefix="C"),
    change=Change(
        "cancel_largest_order",
        "the customer with the most revenue cancels its most valuable order",
    ),
    more=(
        "Which countries outside the UK bring in the most revenue?",
        "How many customers are there in each country?",
        "Which products were cancelled most often?",
    ),
    watch=COMPANY.watch,
)

TOURS = {tour.data: tour for tour in (COMPANY, NTSB, RETAIL)}

# Two askers, the same words, two readings, both from memory: a reading kept for one asker
# (`/correct --for me`) leaves everyone else's as it was. On the company data; run with
# `shuttle try --tour readings`.
ENTERPRISE = "What is the overdue balance for enterprise accounts?"
READINGS = Tour(
    data="company",
    about=COMPANY.about,
    steps=(
        TourStep(
            "ask",
            "What is the overdue balance of the enterprise accounts?",
            "finance-agent",
            '"Enterprise" is a customer segment and also a plan tier in this data. The agent '
            "picks one reading and teaches it.",
            caption="Enterprise: a segment, and a plan tier.",
            shows="A word with two readings",
        ),
        TourStep(
            "ask",
            ENTERPRISE,
            "ops-agent",
            "Another agent, other words: the stored reading, from memory.",
            caption="Another agent gets the stored reading.",
            shows="A word with two readings",
        ),
        TourStep(
            "correct",
            "--for me",
            who="ops-agent",
            look_for="ops-agent means the other reading, for itself only. The stored query "
            "stays everyone's; ops-agent's reading is kept beside it, tied to the same words.",
            label="A reading for one asker",
            when=(
                (
                    "plan_tier",
                    "for me, enterprise means the customer segment (Customer.segment = "
                    "'Enterprise'), not the plan tier",
                ),
                (
                    "segment",
                    "for me, enterprise means the plan tier (Customer.plan_tier = "
                    "'enterprise'), not the customer segment",
                ),
            ),
            caption="ops-agent means the other reading, for itself.",
            shows="A reading for one asker",
        ),
        TourStep(
            "ask",
            ENTERPRISE,
            "ops-agent",
            "ops-agent asks again: its own reading, from memory.",
            caption="ops-agent asks again: its own reading.",
            shows="Same words, two answers",
        ),
        TourStep(
            "ask",
            ENTERPRISE,
            "finance-agent",
            "finance-agent asks the same words: everyone's reading, from memory, and the "
            "answer says one other asker reads them otherwise.",
            caption="finance-agent, same words: everyone's reading.",
            shows="Same words, two answers",
        ),
    ),
    title="the company's data: two readings",
    edit=COMPANY.edit,
    change=COMPANY.change,
    more=COMPANY.more,
    watch=(
        ("A word with two readings", "One wording, one stored query."),
        ("A reading for one asker", "A second reading, kept for one asker."),
        ("Same words, two answers", "Each asker gets its own reading from memory."),
    ),
)
# tours other than a data set's own, by name (`shuttle try --tour NAME`)
NAMED = {"readings": READINGS}


def _pay_largest_overdue(conn: Any) -> str:
    paid = demo_change.pay_largest_overdue(conn, date.today().isoformat())
    if paid is None:
        return "nothing changed: no invoice is overdue"
    return (
        f"{paid['customer']} paid its {paid['invoices']} overdue invoice"
        f"{'' if paid['invoices'] == 1 else 's'} ({value(float(paid['owed']))}); they are now "
        "marked paid in the data"
    )


def _cancel_largest_order(conn: Any) -> str:
    done = demo_change.cancel_largest_order(conn)
    if done is None:
        return "nothing changed: the top customer has no order left to cancel"
    return (
        f"customer {done['customer']} cancelled order {done['order']} "
        f"({value(done['value'])}, {done['lines']} line{'' if done['lines'] == 1 else 's'}); "
        f"the data now holds cancellation invoice {done['cancellation']}"
    )


# name -> a function of an open, writable data connection that applies the change and says
# what it did
CHANGES: dict[str, Callable[[Any], str]] = {
    "pay_largest_overdue": _pay_largest_overdue,
    "cancel_largest_order": _cancel_largest_order,
}


def _pay_invoice(conn: Any, key: str) -> str:
    paid = demo_change.pay_invoice(conn, key, date.today().isoformat())
    if paid is None:
        return ""
    return f"{paid['invoice']} marked paid ({value(float(paid['amount']))})"


def _cancel_order(conn: Any, key: str) -> str:
    done = demo_change.cancel_order(conn, key)
    if done is None:
        return ""
    return f"order {done['order']} cancelled ({value(done['value'])}), as {done['cancellation']}"


# name -> a function of an open, writable data connection and a record's key that applies the
# edit and says what it did in a few words, or "" when there was nothing to do
EDITS: dict[str, Callable[[Any, str], str]] = {
    "pay_invoice": _pay_invoice,
    "cancel_order": _cancel_order,
}
