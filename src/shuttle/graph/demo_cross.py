"""Gold Cypher for the graph step of the demo's cross-store questions, and the cross shapes.

A cross-store question is answered by a graph lookup that finds customers (always returning
`customer_id` and `customer`), a SQL lookup over those ids (a list template of
`shuttle.targets.demo_sql`) and an inner join of the two on the customer id. `cand` draws real
parameter values from the graph. Text and one read helper only.
"""

from __future__ import annotations

from typing import Any

import relate

GRAPH_STEPS = {
    "customers_in_segment": {
        "question": "Which customers are in the {segment} segment?",
        "cypher": "MATCH (c:Customer) WHERE c.segment = $segment "
        "RETURN c.id AS customer_id, c.name AS customer ORDER BY c.id",
        "cand": "MATCH (c:Customer) RETURN DISTINCT c.segment AS segment ORDER BY segment",
    },
    "customers_in_region": {
        "question": "Which customers are in the {region} region?",
        "cypher": "MATCH (c:Customer) WHERE c.region = $region "
        "RETURN c.id AS customer_id, c.name AS customer ORDER BY c.id",
        "cand": "MATCH (c:Customer) RETURN DISTINCT c.region AS region ORDER BY region",
    },
    "customers_on_plan_tier": {
        "question": "Which customers are on the {plan_tier} plan tier?",
        "cypher": "MATCH (c:Customer) WHERE c.plan_tier = $plan_tier "
        "RETURN c.id AS customer_id, c.name AS customer ORDER BY c.id",
        "cand": "MATCH (c:Customer) RETURN DISTINCT c.plan_tier AS plan_tier ORDER BY plan_tier",
    },
    "customers_reporting_incident": {
        "question": "Which customers opened tickets linked to incident {id}?",
        "cypher": "MATCH (i:Incident {id: $id})<-[:LINKED_TO_INCIDENT]-(:Ticket)<-[:OPENED]-"
        "(c:Customer) RETURN DISTINCT c.id AS customer_id, c.name AS customer ORDER BY c.id",
        "cand": "MATCH (i:Incident)<-[:LINKED_TO_INCIDENT]-(:Ticket)<-[:OPENED]-(c:Customer) "
        "WITH i, count(DISTINCT c) AS n WHERE n >= 3 RETURN i.id AS id ORDER BY n DESC, i.id "
        "LIMIT 4",
    },
    "churned_customers": {
        "question": "Which customers have churned?",
        "cypher": "MATCH (c:Customer {status: 'churned'}) "
        "RETURN c.id AS customer_id, c.name AS customer ORDER BY c.id",
        "cand": None,
    },
}

# (shape id, graph step, SQL list template, phrasings, required gold columns)
CROSS_SHAPES = [
    (
        "cross_segment_payments", "customers_in_segment", "payments_for_customers",
        [
            "How much has each {segment} customer paid us in total?",
            "For the customers in the {segment} segment, what is the total amount each has paid?",
            "Total payments per customer across the {segment} segment.",
            "List every {segment} customer with the sum of their payments.",
        ],
        ["customer", "total_paid"],
    ),
    (
        "cross_region_nps", "customers_in_region", "nps_for_customers",
        [
            "What average NPS score did each customer in the {region} region give?",
            "For every customer in {region}, show their average NPS score.",
            "Average NPS per customer for the {region} region.",
            "How do the customers in the {region} region rate us on NPS, on average each?",
        ],
        ["customer", "avg_nps"],
    ),
    (
        "cross_tier_usage", "customers_on_plan_tier", "usage_for_customers",
        [
            "How many API calls did each customer on the {plan_tier} plan tier make?",
            "Total API calls per customer for the {plan_tier} plan tier.",
            "For customers on the {plan_tier} tier, how much API traffic did each generate?",
            "Show API call totals for every customer on the {plan_tier} plan tier.",
        ],
        ["customer", "api_calls"],
    ),
    (
        "cross_incident_nps", "customers_reporting_incident", "nps_for_customers",
        [
            "What average NPS score did each customer who opened tickets about incident {id} "
            "give?",
            "For the customers with tickets linked to incident {id}, show each one's average "
            "NPS score.",
            "Average NPS of every customer that reported incident {id}.",
            "How do the customers affected by incident {id} score us on NPS, each on average?",
        ],
        ["customer", "avg_nps"],
    ),
    (
        "cross_churned_payments", "churned_customers", "payments_for_customers",
        [
            "How much did each churned customer pay us in total?",
            "For the customers that have churned, what is the total each one paid?",
            "Total payments from every churned customer.",
            "List the churned customers with the sum of what each paid us.",
        ],
        ["customer", "total_paid"],
    ),
]  # fmt: skip


def read(conn: relate.Connection, cypher: str, params: dict[str, Any] | None = None) -> list[dict]:
    """Rows of one read-only gold query (asserted read-only before it runs)."""
    assert conn.classify(cypher, params or {}).query_type == "r", cypher
    return conn.execute(cypher, params or {}).data()
