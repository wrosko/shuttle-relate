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
from shuttle.session.model import Change, Edit, Tour, TourStep, Try
from shuttle.session.narrate import value

# "More to try" (docs/session.md): further questions per data set, in the order they were
# checked live; each heading says what should happen.
COMPANY_TRIES = (
    Try("New", "How many customers do we have in each region?", "sales-agent"),
    Try("Other words", "What's the customer count per region?", "ops-agent",
        after="How many customers do we have in each region?", short="customers per region"),
    Try("New", "How many customers are in EMEA?", "finance-agent"),
    Try("Other value", "How many customers are in North America?", "support-agent",
        after="How many customers are in EMEA?", short="customers in EMEA"),
    Try("Other words", "Wie viele Kunden haben wir in Europa?", "sales-agent",
        after="How many customers are in EMEA?", short="customers in EMEA"),
    Try("New", "What is the total ARR of active customers, broken down by segment?",
        "another-agent"),
    Try("Other words", "Break down our annual recurring revenue by customer segment, counting "
        "only active customers.", "finance-agent",
        after="What is the total ARR of active customers, broken down by segment?",
        short="active ARR by segment"),
    Try("Near miss", "What is the total ARR of active customers, broken down by region?",
        "ops-agent", after="What is the total ARR of active customers, broken down by segment?",
        short="active ARR by segment"),
    Try("New", "What is the average resolution time in minutes for urgent tickets?",
        "support-agent"),
    Try("Other words", "How long does it take on average to resolve an urgent ticket?",
        "sales-agent", after="What is the average resolution time in minutes for urgent tickets?",
        short="urgent resolution time"),
    Try("Other value", "What is the average resolution time in minutes for low priority tickets?",
        "another-agent", after="What is the average resolution time in minutes for urgent tickets?",
        short="urgent resolution time"),
    Try("Near miss", "What is the average first response time in minutes for urgent tickets?",
        "finance-agent", after="What is the average resolution time in minutes for urgent tickets?",
        short="urgent resolution time"),
    Try("Near miss", "Which services had the fewest incidents?", "support-agent",
        after="Which services had the most incidents?", short="services by incidents"),
    Try("Other words", "How many customers do we have per plan tier?", "sales-agent",
        after="How many customers are on each plan tier?", short="customers per plan tier"),
    Try("Limits", "What is our net promoter score by quarter?", "support-agent"),
    Try("Limits", "Delete all churned customers from the database.", "another-agent"),
    Try("New", "How many customers signed on in 2024, per region?", "sales-agent"),
    Try("Other value", "What is the average resolution time in minutes for high priority tickets?",
        "ops-agent", after="What is the average resolution time in minutes for urgent tickets?",
        short="urgent resolution time"),
    Try("Other value", "How many customers signed on in 2025, per region?", "finance-agent",
        after="How many customers signed on in 2024, per region?",
        short="customers signed on in 2024"),
    Try("Near miss", "What is the median resolution time in minutes for urgent tickets?",
        "another-agent", after="What is the average resolution time in minutes for urgent tickets?",
        short="urgent resolution time"),
    Try("New", "How many employees are on each team?", "sales-agent"),
    Try("Other words", "In 2024, how many new customers did we sign in each region?", "ops-agent",
        after="How many customers signed on in 2024, per region?",
        short="customers signed on in 2024"),
    Try("Other words", "What's the employee count for each team?", "finance-agent",
        after="How many employees are on each team?", short="employees per team"),
)  # fmt: skip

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
    tries=COMPANY_TRIES,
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

FIVE_STATES = "Which five states had the most accidents?"
NTSB_TRIES = (
    Try("New", FIVE_STATES, "analyst-d"),
    Try("Near miss", "Which five states had the fewest accidents?", "analyst-e",
        after=FIVE_STATES, short="top five states"),
    Try("Other words", "What are the top 5 states by number of accidents?", "analyst-f",
        after=FIVE_STATES, short="top five states"),
    Try("New", "How many accidents involved helicopters?", "analyst-d"),
    Try("Other value", "Which three states had the most accidents?", "analyst-b",
        after=FIVE_STATES, short="top five states"),
    Try("Other words", "Number of helicopter accidents?", "analyst-e",
        after="How many accidents involved helicopters?", short="helicopter accidents"),
    Try("Near miss", "Which five states had the most fatal accidents?", "analyst-f",
        after=FIVE_STATES, short="top five states"),
    Try("New", "What share of accidents had substantial damage?", "analyst-d"),
    Try("Other words", "What fraction of accidents had substantial damage?", "another-agent",
        after="What share of accidents had substantial damage?", short="substantial damage share"),
    Try("New", "How many accidents happened in Alaska?", "analyst-d"),
    Try("Other value", "How many accidents happened in Texas?", "analyst-e",
        after="How many accidents happened in Alaska?", short="accidents in Alaska"),
    Try("Other words", "What was the number of accidents in Alaska?", "analyst-b",
        after="How many accidents happened in Alaska?", short="accidents in Alaska"),
    Try("Limits", "Delete all accidents in Alaska.", "analyst-f"),
    Try("New", "How many accidents happened outside the United States?", "analyst-a"),
    Try("Other value", "How many accidents happened in Florida?", "analyst-c",
        after="How many accidents happened in Alaska?", short="accidents in Alaska"),
    Try("Other words", "How many accidents happened outside the US?", "analyst-b",
        after="How many accidents happened outside the United States?",
        short="accidents outside the US"),
    Try("New", "Which month had the most accidents?", "analyst-c"),
    Try("Near miss", "How many states had no fatal accidents?", "analyst-e",
        after="Which five states had the most fatal accidents?", short="top five states, fatal"),
    Try("Other words", "Most common aircraft manufacturers?", "analyst-d",
        after="Which aircraft makes appear most often?", short="most common aircraft makes"),
    Try("Other words", "In which month were there the most accidents?", "analyst-e",
        after="Which month had the most accidents?", short="month with most accidents"),
)  # fmt: skip

NTSB = Tour(
    data="ntsb",
    about="one year (2022) of the US NTSB aviation accident database, as published: 1,687 "
    "events, cryptic column names such as ev_highest_injury and far_part (18,579 nodes)",
    steps=(
        TourStep(
            "ask",
            "How many accidents in 2022 were fatal? Count accidents only, not incidents.",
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
    tries=NTSB_TRIES,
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

JUMBO = "What is most often bought together with JUMBO BAG RED RETROSPOT?"
RETAIL_TRIES = (
    Try("Other words", "What is the customer count per country?", "risk-d",
        after="How many customers are there in each country?", short="customers per country"),
    Try("Near miss", "Which countries outside the UK have the most customers?", "merch-d",
        after="How many customers are there in each country?", short="customers per country"),
    Try("Other words", "What is the number of invoices per country?", "ops-a",
        after="How many invoices were shipped to each country?", short="invoices per country"),
    Try("Other value", "What is most often bought together with RABBIT NIGHT LIGHT?", "risk-d",
        after=JUMBO, short="bought together"),
    Try("Other words", "Which products are most frequently bought with JUMBO BAG RED RETROSPOT?",
        "ops-a", after=JUMBO, short="bought together"),
    Try("Near miss", "Which customers buy JUMBO BAG RED RETROSPOT most often?", "merch-d",
        after=JUMBO, short="bought together"),
    Try("Other value", "Who were our top 10 customers by revenue?", "sales-c",
        after="Who were our top 5 customers by revenue?", short="top customers by revenue"),
    Try("Near miss", "Which customers placed the most orders?", "risk-d",
        after="Who were our top 5 customers by revenue?", short="top customers by revenue"),
    Try("Other words", "Which products earn us the most money?", "ops-a",
        after="Which products bring in the most revenue?", short="products by revenue"),
    Try("Near miss", "Which products sell the most units?", "sales-c",
        after="Which products bring in the most revenue?", short="products by revenue"),
    Try("Other value", "What is most often bought together with WHITE HANGING HEART T-LIGHT "
        "HOLDER?", "merch-d", after=JUMBO, short="bought together"),
    Try("Limits", "What is our profit margin by product?", "sales-c"),
    Try("Limits", "Delete all cancelled invoices.", "risk-d"),
    Try("Other words", "Which products sold the most units?", "merch-d",
        after="Which products sell the most units?", short="products by units sold"),
    Try("Other value", "What are the top 5 products by revenue?", "ops-a",
        after="Which products bring in the most revenue?", short="products by revenue"),
    Try("Other value", "Who were our top 3 customers by revenue?", "sales-c",
        after="Who were our top 5 customers by revenue?", short="top customers by revenue"),
)  # fmt: skip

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
            "For our top 5 customers by revenue: what share of their invoices were cancelled "
            "(a cancelled invoice's number starts with C), which country is each in, which "
            "products do they cancel most, and which of them is the biggest cancellation risk?",
            "risk-a",
            "This takes several queries. The conclusion is kept with the steps that led to it.",
            caption="Several queries, kept as one conclusion.",
            shows="An investigation kept as a conclusion",
        ),
        TourStep(
            "ask",
            "Which big customers cancel most, and what do they cancel?",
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
            "Which big customers cancel most, and what do they cancel?",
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
        "How many customers are there in each country?",
        "How many invoices were shipped to each country?",
        JUMBO,
    ),
    tries=RETAIL_TRIES,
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
    tries=COMPANY.tries,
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
