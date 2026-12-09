"""Gold SQL for the demo's SQL-only questions and the list templates cross-store plans feed.

A shape is one gold SQL template plus hand-written phrasings and a recipe for drawing real
parameter values (a SELECT whose rows become parameter dicts, or a list of dicts). Every value
that varies is a named parameter; fixed vocabulary that is part of the question's meaning stays
in the text. Every multi-row query has a total ORDER BY. `required` names the gold columns an
answer must hold (the repo's required-columns scorer). Text only: nothing here runs SQL.
"""

from __future__ import annotations

MONTHS_2026 = [
    {"start": f"2026-{m:02d}-01", "end": f"2026-{m + 1:02d}-01", "label": f"{name} 2026"}
    for m, name in enumerate(
        ["January", "February", "March", "April", "May", "June", "July", "August", "September",
         "October"], 1)
]  # fmt: skip
SINCE = [
    {"since": "2025-06-01", "label": "June 2025"},
    {"since": "2026-01-01", "label": "January 2026"},
    {"since": "2026-04-01", "label": "April 2026"},
    {"since": "2026-08-01", "label": "August 2026"},
]
_CUSTOMERS = "SELECT customer_id FROM billing_accounts ORDER BY customer_id"
_METHODS = "SELECT DISTINCT method FROM payments ORDER BY method"

SQL_SHAPES: list[dict] = []


def shape(id: str, sql: str, templates: list[str], required: list[str], cand=None) -> None:
    SQL_SHAPES.append(
        {"id": id, "sql": " ".join(sql.split()), "templates": templates, "required": required,
         "cand": cand}
    )  # fmt: skip


shape(
    "sql_paid_by_method",
    """SELECT method, round(sum(amount), 2) AS total_paid, count(*) AS payments
       FROM payments GROUP BY method ORDER BY total_paid DESC, method""",
    [
        "How much money came in through each payment method?",
        "Break down total payments received by payment method.",
        "What are the payment totals per method of payment?",
    ],
    ["method", "total_paid"],
)
shape(
    "sql_paid_in_window",
    """SELECT round(sum(amount), 2) AS total_paid, count(*) AS payments FROM payments
       WHERE paid_on >= :start AND paid_on < :end""",
    [
        "How much did customers pay us in {label}?",
        "What was the total of payments received during {label}?",
        "Total cash collected in {label}?",
        "Sum of all payments dated {label}.",
    ],
    ["total_paid"],
    MONTHS_2026,
)
shape(
    "sql_customer_payments",
    """SELECT round(sum(amount), 2) AS total_paid, count(*) AS payments,
              max(paid_on) AS last_paid_on
       FROM payments WHERE customer_id = :customer_id""",
    [
        "How much has customer {customer_id} paid us in total?",
        "What is the lifetime payment total for account {customer_id}?",
        "Total payments received from {customer_id}, and when was the last one?",
        "Add up everything {customer_id} has paid.",
    ],
    ["total_paid"],
    _CUSTOMERS,
)
shape(
    "sql_method_payments_since",
    """SELECT count(*) AS payments, round(sum(amount), 2) AS total_paid FROM payments
       WHERE method = :method AND paid_on >= :since""",
    [
        "How many {method} payments have we received since {label}?",
        "Count the payments made by {method} from {label} onwards.",
        "Number and total of {method} payments since the start of {label}.",
        "Since {label}, how many payments came in by {method}?",
    ],
    ["payments"],
    [{"method": m, **s} for m, s in zip(["card", "wire", "ach", "check"], SINCE, strict=True)],
)
shape(
    "sql_top_api_customers",
    """SELECT customer_id, sum(api_calls) AS api_calls FROM usage_daily
       GROUP BY customer_id ORDER BY api_calls DESC, customer_id LIMIT :k""",
    [
        "Which {k} customers made the most API calls?",
        "Top {k} accounts by total API call volume.",
        "Rank the {k} heaviest API users by number of calls.",
        "Who are the {k} customers with the highest API usage?",
    ],
    ["customer_id", "api_calls"],
    [{"k": k} for k in (3, 5, 8, 10)],
)
shape(
    "sql_customer_usage",
    """SELECT round(avg(api_calls), 1) AS avg_daily_api_calls,
              max(active_seats) AS peak_active_seats
       FROM usage_daily WHERE customer_id = :customer_id""",
    [
        "What is the average daily API call volume for {customer_id}?",
        "How many API calls a day does account {customer_id} make on average?",
        "Average daily API usage and peak active seats of {customer_id}?",
        "Typical daily API traffic from {customer_id}.",
    ],
    ["avg_daily_api_calls"],
    "SELECT DISTINCT customer_id FROM usage_daily ORDER BY customer_id",
)
shape(
    "sql_nps_by_channel",
    """SELECT channel, round(avg(score), 2) AS avg_score, count(*) AS responses
       FROM nps_responses GROUP BY channel ORDER BY channel""",
    [
        "What is the average NPS score per survey channel?",
        "Compare average NPS scores across the channels the survey was answered on.",
        "Average NPS by response channel, with the number of responses.",
    ],
    ["channel", "avg_score"],
)
shape(
    "sql_low_nps_customers",
    """SELECT customer_id, count(*) AS low_scores FROM nps_responses
       WHERE score <= :threshold GROUP BY customer_id
       ORDER BY low_scores DESC, customer_id LIMIT 10""",
    [
        "Which customers most often gave an NPS score of {threshold} or lower?",
        "Who gave NPS ratings at or below {threshold} the most times?",
        "Customers with the most NPS responses scoring {threshold} or less.",
        "List the accounts with the most NPS scores no higher than {threshold}.",
    ],
    ["customer_id", "low_scores"],
    [{"threshold": t} for t in (4, 5, 6, 7)],
)
shape(
    "sql_customer_nps",
    """SELECT responded_on, score, channel FROM nps_responses
       WHERE customer_id = :customer_id ORDER BY responded_on, response_id""",
    [
        "Show the NPS responses from {customer_id}.",
        "What NPS scores has account {customer_id} given, and when?",
        "List every NPS survey answer by {customer_id} in date order.",
        "NPS history for {customer_id}.",
    ],
    ["responded_on", "score"],
    "SELECT DISTINCT customer_id FROM nps_responses ORDER BY customer_id",
)
shape(
    "sql_accounts_by_country",
    """SELECT customer_id, payment_terms_days, credit_limit FROM billing_accounts
       WHERE billing_country = :country ORDER BY credit_limit DESC, customer_id""",
    [
        "Which billing accounts are billed in {country}?",
        "List the accounts with a billing country of {country} and their credit limits.",
        "What are the payment terms of the accounts billed in {country}?",
        "Accounts invoiced in {country}.",
    ],
    ["customer_id"],
    "SELECT DISTINCT billing_country AS country FROM billing_accounts ORDER BY country",
)
shape(
    "sql_busiest_usage_day",
    """SELECT day, sum(api_calls) AS api_calls FROM usage_daily
       GROUP BY day ORDER BY api_calls DESC, day LIMIT 1""",
    [
        "On which day were the most API calls made in total?",
        "What was the single busiest day for API traffic across all customers?",
        "Which date had the highest combined API call volume?",
    ],
    ["day", "api_calls"],
)
shape(
    "sql_largest_payments",
    """SELECT payment_id, customer_id, amount, paid_on FROM payments
       WHERE method = :method ORDER BY amount DESC, payment_id LIMIT :k""",
    [
        "What are the {k} largest {method} payments?",
        "Show the {k} biggest payments made by {method}.",
        "Top {k} {method} payments by amount.",
        "Which {k} payments by {method} were the largest?",
    ],
    ["payment_id", "amount"],
    [{"method": m, "k": k} for m, k in (("wire", 3), ("card", 5), ("ach", 4), ("check", 2))],
)

# Templates a cross-store plan feeds: each takes a list of customer ids found in another store.
LIST_TEMPLATES = {
    "payments_for_customers": {
        "question": "Total amount paid by each customer in a given list of customers",
        "sql": "SELECT customer_id, round(sum(amount), 2) AS total_paid, count(*) AS payments "
        "FROM payments WHERE customer_id IN (:customer_ids) GROUP BY customer_id "
        "ORDER BY customer_id",
    },
    "nps_for_customers": {
        "question": "Average NPS score given by each customer in a given list of customers",
        "sql": "SELECT customer_id, round(avg(score), 2) AS avg_nps, count(*) AS responses "
        "FROM nps_responses WHERE customer_id IN (:customer_ids) GROUP BY customer_id "
        "ORDER BY customer_id",
    },
    "usage_for_customers": {
        "question": "Total API calls made by each customer in a given list of customers",
        "sql": "SELECT customer_id, sum(api_calls) AS api_calls, "
        "max(active_seats) AS peak_active_seats FROM usage_daily "
        "WHERE customer_id IN (:customer_ids) GROUP BY customer_id ORDER BY customer_id",
    },
    "terms_for_customers": {
        "question": "Billing country, payment terms and credit limit of each customer in a "
        "given list of customers",
        "sql": "SELECT customer_id, billing_country, payment_terms_days, credit_limit "
        "FROM billing_accounts WHERE customer_id IN (:customer_ids) ORDER BY customer_id",
    },
}
LIST_EXAMPLE = {"customer_ids": ["CUS-00001", "CUS-00002"]}
