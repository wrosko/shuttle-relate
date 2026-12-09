"""Query shapes for the Larkspur question set.

A shape is one gold Cypher template plus hand-written phrasings and a recipe for drawing real
parameter values from the store. Conventions:

* every value that varies (names, ids, dates, thresholds, categories) is a `$parameter`;
  fixed vocabulary that is part of the question's meaning ("active", open ticket statuses) is
  literal Cypher text;
* all parameters are JSON-native (strings, numbers, lists). Dates and datetimes are ISO strings,
  converted in the query with `date($x)` / `localdatetime($x)`;
* every multi-row query has a total ORDER BY (tie-broken by id) so the stored sample is stable;
* `hops` is the number of relationships in the longest path the query walks (upper bound for
  variable-length patterns); `areas` are the business areas whose data the query touches.

`cand` is a Cypher string (rows become parameter/format dicts) or a callable `(ctx) -> [dict]`.
Dict keys that the Cypher does not reference are used only to fill the phrasing.
"""

from __future__ import annotations

import datetime as dt

C, S, E = "commercial", "support", "engineering"
OPEN = "['open','pending','escalated']"


def _months():
    out = []
    for y, m in [(2025, i) for i in range(1, 13)] + [(2026, i) for i in range(1, 11)]:
        a = dt.date(y, m, 1)
        b = dt.date(y + (m == 12), m % 12 + 1, 1)
        out.append(
            dict(
                start=a.isoformat(),
                end=b.isoformat(),
                end_incl=(b - dt.timedelta(days=1)).isoformat(),
                label=a.strftime("%B %Y"),
            )
        )
    return out


def _quarters():
    out = []
    for y, qn in [(2025, 1), (2025, 2), (2025, 3), (2025, 4), (2026, 1), (2026, 2), (2026, 3)]:
        a = dt.date(y, 3 * qn - 2, 1)
        b = dt.date(y + (qn == 4), (3 * qn) % 12 + 1, 1)
        out.append(
            dict(
                start=a.isoformat(),
                end=b.isoformat(),
                end_incl=(b - dt.timedelta(days=1)).isoformat(),
                label=f"Q{qn} {y}",
            )
        )
    return out


WINDOWS = _months() + _quarters()
SINCE = [
    dict(start=f"{y}-{m:02d}-01", label=dt.date(y, m, 1).strftime("%B %Y"))
    for y, m in [
        (2025, 3),
        (2025, 6),
        (2025, 9),
        (2025, 12),
        (2026, 2),
        (2026, 4),
        (2026, 6),
        (2026, 8),
        (2026, 9),
    ]
]
FUTURE = [
    dict(start=a, end=b, end_incl=ei, label=lab)
    for a, b, ei, lab in [
        ("2026-12-01", "2027-01-01", "2026-12-31", "December 2026"),
        ("2027-01-01", "2027-02-01", "2027-01-31", "January 2027"),
        ("2027-02-01", "2027-03-01", "2027-02-28", "February 2027"),
        ("2026-12-01", "2027-03-01", "2027-02-28", "the next three months"),
        ("2027-03-01", "2027-04-01", "2027-03-31", "March 2027"),
        ("2027-04-01", "2027-05-01", "2027-04-30", "April 2027"),
    ]
]


def cross(rows, wins, rng, cap=30):
    rows = list(rows)
    if len(rows) > cap:
        rows = rng.sample(rows, cap)
    return [{**r, **w} for r in rows for w in rng.sample(wins, min(4, len(wins)))]


def grid(**axes):
    keys = list(axes)
    out = [{}]
    for k in keys:
        out = [{**o, k: v} for o in out for v in axes[k]]
    return out


SHAPES = []


def shape(id, areas, hops, cypher, templates, cand=None, n=7):
    SHAPES.append(
        dict(
            id=id,
            areas=areas,
            hops=hops,
            cypher=" ".join(cypher.split()),
            templates=templates,
            cand=cand,
            n=n,
        )
    )


CUST = "MATCH (c:Customer) RETURN c.name AS name ORDER BY c.id"
CUST_T = "MATCH (c:Customer)-[:OPENED]->(t:Ticket) WITH c, count(t) AS n WHERE n >= 3 RETURN c.name AS name ORDER BY c.id"

# ------------------------------------------------------------------ commercial
shape(
    "customer_profile",
    [C],
    0,
    "MATCH (c:Customer {name: $name}) RETURN c.id AS id, c.segment AS segment, c.region AS region, c.plan_tier AS plan_tier, c.arr AS arr, c.status AS status",
    [
        "What segment, region and plan tier is {name}?",
        "Give me the account profile for {name}.",
        "How big is {name} and where are they based?",
        "Show the ARR and status of the customer {name}.",
    ],
    CUST,
)

shape(
    "customers_by_region_segment",
    [C],
    0,
    "MATCH (c:Customer) WHERE c.region = $region AND c.segment = $segment AND c.status = 'active' RETURN c.name AS name, c.arr AS arr ORDER BY c.arr DESC, c.id LIMIT 25",
    [
        "Which active {segment} customers are in {region}?",
        "List the {segment} accounts in the {region} region that are still active.",
        "Who are our current {region} customers in the {segment} segment?",
    ],
    "MATCH (c:Customer {status: 'active'}) RETURN DISTINCT c.region AS region, c.segment AS segment ORDER BY region, segment",
)

shape(
    "top_customers_by_arr",
    [C],
    0,
    "MATCH (c:Customer) WHERE c.region = $region AND c.status = 'active' RETURN c.name AS name, c.arr AS arr, c.segment AS segment ORDER BY c.arr DESC, c.id LIMIT $k",
    [
        "Who are the top {k} customers by ARR in {region}?",
        "Which {k} {region} accounts bring in the most recurring revenue?",
        "Rank the {k} biggest active customers in {region} by ARR.",
    ],
    lambda x: [
        {**r, "k": k}
        for r in x.q("MATCH (c:Customer) RETURN DISTINCT c.region AS region ORDER BY region")
        for k in (3, 5, 10)
    ],
)

shape(
    "arr_by_plan_tier",
    [C],
    0,
    "MATCH (c:Customer) WHERE c.region = $region AND c.status = 'active' RETURN c.plan_tier AS plan_tier, count(*) AS customers, round(sum(c.arr), 2) AS total_arr ORDER BY total_arr DESC, plan_tier",
    [
        "How much ARR does each plan tier contribute in {region}?",
        "Break down active {region} revenue by plan tier.",
        "For {region}, what is the customer count and total ARR per plan tier?",
    ],
    "MATCH (c:Customer) RETURN DISTINCT c.region AS region ORDER BY region",
    n=4,
)

shape(
    "customers_per_segment_by_status",
    [C],
    0,
    "MATCH (c:Customer) WHERE c.status = $status RETURN c.segment AS segment, count(*) AS customers ORDER BY customers DESC, segment",
    [
        "How many {status} customers do we have in each segment?",
        "Break down our {status} customers by segment.",
        "Count {status} accounts per segment.",
    ],
    "MATCH (c:Customer) RETURN DISTINCT c.status AS status ORDER BY status",
    n=3,
)

shape(
    "customers_without_active_subscription",
    [C],
    1,
    "MATCH (c:Customer) WHERE NOT EXISTS { (c)-[:HAS_SUBSCRIPTION]->(:Subscription {status: 'active'}) } RETURN c.name AS name, c.status AS status, c.churned_on AS churned_on, c.peak_arr AS peak_arr ORDER BY c.peak_arr DESC, c.id LIMIT 50",
    [
        "Which customers have no active subscription?",
        "List accounts that are not currently paying us.",
        "Who has no live subscription at the moment?",
        "Show customers without an active plan, biggest first.",
    ],
    None,
)

shape(
    "segment_without_active_subscription",
    [C],
    1,
    "MATCH (c:Customer) WHERE c.segment = $segment AND NOT EXISTS { (c)-[:HAS_SUBSCRIPTION]->(:Subscription {status: 'active'}) } RETURN c.name AS name, c.status AS status, c.peak_arr AS peak_arr ORDER BY c.peak_arr DESC, c.id LIMIT 25",
    [
        "Which {segment} customers have no active subscription?",
        "Show {segment} accounts with nothing active on their plan.",
        "In the {segment} segment, who is not on an active subscription?",
    ],
    "MATCH (c:Customer) WHERE NOT EXISTS { (c)-[:HAS_SUBSCRIPTION]->(:Subscription {status: 'active'}) } RETURN DISTINCT c.segment AS segment ORDER BY segment",
    n=4,
)

shape(
    "customers_by_product_tier",
    [C],
    2,
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(s:Subscription {status: 'active'})-[:FOR_PRODUCT]->(p:Product {name: $product}) WHERE s.plan_tier = $tier RETURN c.name AS name, s.seats AS seats, s.mrr AS mrr ORDER BY s.mrr DESC, c.id LIMIT 20",
    [
        "Which customers have an active {tier} subscription to {product}?",
        "Who is on the {tier} plan of {product} right now?",
        "List {product} subscribers on the {tier} tier, largest first.",
    ],
    "MATCH (p:Product)<-[:FOR_PRODUCT]-(s:Subscription {status: 'active'}) RETURN DISTINCT p.name AS product, s.plan_tier AS tier ORDER BY product, tier",
)

shape(
    "overdue_invoices_for_customer",
    [C],
    2,
    "MATCH (c:Customer {name: $name})-[:HAS_SUBSCRIPTION]->(s:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: 'overdue'}) RETURN i.number AS invoice, s.id AS subscription, i.amount AS amount, i.due_on AS due_on ORDER BY i.due_on, i.id",
    [
        "Does {name} have any overdue invoices?",
        "Show unpaid invoices past due for {name}.",
        "What does {name} owe us on overdue invoices, and since when?",
    ],
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->()-[:HAS_INVOICE]->(:Invoice {status: 'overdue'}) RETURN DISTINCT c.name AS name ORDER BY name",
)

shape(
    "overdue_by_region",
    [C],
    2,
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: 'overdue'}) WHERE i.due_on >= date($start) RETURN c.region AS region, count(i) AS invoices, round(sum(i.amount), 2) AS amount_overdue ORDER BY amount_overdue DESC, region",
    [
        "How much is overdue by region for invoices due since {label}?",
        "Break overdue receivables down by region, counting only invoices due from {start}.",
        "Which region has the most unpaid invoices due after {start}?",
    ],
    lambda x: SINCE[:6],
    n=5,
)

shape(
    "invoice_totals_in_window",
    [C],
    0,
    "MATCH (i:Invoice) WHERE i.issued_on >= date($start) AND i.issued_on < date($end) AND i.status = $status RETURN count(i) AS invoices, round(sum(i.amount), 2) AS total",
    [
        "How many {status} invoices were issued in {label}, and what do they total?",
        "Total value of invoices issued between {start} and {end_incl} that are {status}?",
        "What is the {status} invoice amount for {label}?",
    ],
    lambda x: [
        {**w, "status": s}
        for w in x.rng.sample(WINDOWS, 8)
        for s in ("paid", "overdue", "open", "refunded")
    ],
    n=7,
)

shape(
    "customers_without_contacts",
    [C],
    1,
    "MATCH (c:Customer) WHERE NOT (c)<-[:CONTACT_AT]-(:Contact) RETURN c.name AS name, c.status AS status, c.arr AS arr ORDER BY c.arr DESC, c.id LIMIT 25",
    [
        "Which customers have no contacts on file?",
        "Show accounts we cannot reach because nobody is recorded as a contact.",
        "List customers with zero contacts, biggest ARR first.",
    ],
    None,
)

shape(
    "contact_lookup",
    [C],
    1,
    "MATCH (ct:Contact {email: $email})-[:CONTACT_AT]->(c:Customer) RETURN ct.name AS contact, ct.title AS title, c.name AS customer, c.status AS status",
    [
        "Who is {email} and which customer do they work for?",
        "Look up the contact with email {email}.",
        "Which account does {email} belong to?",
    ],
    "MATCH (ct:Contact) RETURN ct.email AS email ORDER BY ct.id",
)

shape(
    "renewals_in_window",
    [C],
    2,
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(s:Subscription {status: 'active'})-[:FOR_PRODUCT]->(p:Product) WHERE s.renewal_date >= date($start) AND s.renewal_date < date($end) RETURN c.name AS customer, p.name AS product, s.renewal_date AS renewal_date, round(s.mrr * 12, 2) AS arr ORDER BY s.renewal_date, c.id, p.id LIMIT 30",
    [
        "Which subscriptions renew in {label}?",
        "List renewals due between {start} and {end_incl}.",
        "What revenue is up for renewal in {label}, by customer and product?",
    ],
    lambda x: FUTURE,
    n=6,
)

shape(
    "arr_by_product",
    [C],
    2,
    "MATCH (c:Customer {segment: $segment})-[:HAS_SUBSCRIPTION]->(s:Subscription {status: 'active'})-[:FOR_PRODUCT]->(p:Product) WHERE s.billing_cycle = $cycle RETURN p.name AS product, count(s) AS subscriptions, round(sum(s.mrr) * 12, 2) AS arr ORDER BY arr DESC, product",
    [
        "What is the ARR per product for {cycle}-billed {segment} subscriptions?",
        "Compare products by revenue among {segment} customers on {cycle} billing.",
        "How many active {cycle} subscriptions does each product have among {segment} accounts, and what are they worth?",
    ],
    lambda x: grid(
        cycle=["monthly", "annual"], segment=["Enterprise", "Mid-Market", "SMB", "Startup"]
    ),
    n=6,
)

shape(
    "features_of_product",
    [C],
    1,
    "MATCH (p:Product {name: $product})-[:HAS_FEATURE]->(f:Feature) WHERE f.status = $status RETURN f.name AS feature, f.released_on AS released_on ORDER BY f.id",
    [
        "Which {status} features does {product} have?",
        "List the {status} features of {product}.",
        "What is {status} in {product}?",
    ],
    "MATCH (p:Product)-[:HAS_FEATURE]->(f:Feature) RETURN DISTINCT p.name AS product, f.status AS status ORDER BY product, status",
    n=8,
)

shape(
    "multi_product_customers",
    [C],
    2,
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription {status: 'active'})-[:FOR_PRODUCT]->(p:Product) WHERE c.region = $region WITH c, count(DISTINCT p) AS products WHERE products >= $min_products RETURN c.name AS name, products, c.arr AS arr ORDER BY products DESC, c.arr DESC, c.id LIMIT 25",
    [
        "Which {region} customers use at least {min_products} products?",
        "Who in {region} has {min_products} or more active products?",
        "Show {region} accounts that bought {min_products}+ products, widest footprint first.",
    ],
    lambda x: grid(region=["NA", "EMEA", "APAC", "LATAM"], min_products=[2, 3]),
)

shape(
    "csm_book_of_business",
    [C],
    1,
    "MATCH (e:Employee {name: $name})<-[:ACCOUNT_MANAGER]-(c:Customer) WHERE c.status = 'active' RETURN count(c) AS accounts, round(sum(c.arr), 2) AS total_arr, max(c.arr) AS largest_account",
    [
        "How many active accounts does {name} manage and what is their ARR?",
        "What is {name}'s book of business?",
        "Size up the portfolio of customer success manager {name}.",
    ],
    "MATCH (e:Employee)<-[:ACCOUNT_MANAGER]-(c:Customer {status: 'active'}) RETURN DISTINCT e.name AS name ORDER BY name",
)

shape(
    "customers_whose_csm_left",
    [C, E],
    1,
    "MATCH (c:Customer)-[:ACCOUNT_MANAGER]->(e:Employee {active: false}) WHERE c.status = 'active' RETURN c.name AS customer, c.arr AS arr, e.name AS former_csm, e.left_on AS left_on ORDER BY c.arr DESC, c.id",
    [
        "Which active customers are still assigned to an account manager who has left?",
        "Show accounts whose customer success manager is no longer with us.",
        "Who needs a new account manager because theirs departed?",
    ],
    None,
)

shape(
    "churned_customers_owing",
    [C],
    2,
    "MATCH (c:Customer {status: 'churned'})-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: 'overdue'}) RETURN c.name AS customer, c.churned_on AS churned_on, count(i) AS overdue_invoices, round(sum(i.amount), 2) AS amount ORDER BY amount DESC, customer LIMIT 20",
    [
        "Which churned customers still owe us money?",
        "List former customers with overdue invoices and how much they owe.",
        "Are there lost accounts with unpaid invoices?",
    ],
    None,
)

# ------------------------------------------------------------------ support
shape(
    "open_tickets_by_priority",
    [S],
    0,
    f"MATCH (t:Ticket) WHERE t.status IN {OPEN} AND t.channel = $channel RETURN t.priority AS priority, count(*) AS tickets ORDER BY tickets DESC, priority",
    [
        "How many open {channel} tickets are there at each priority?",
        "Break down unresolved {channel} tickets by priority.",
        "For the {channel} channel, what is waiting on us, grouped by priority?",
    ],
    lambda x: [{"channel": c} for c in ("email", "portal", "chat", "phone")],
    n=4,
)

shape(
    "customer_tickets_in_window",
    [C, S],
    1,
    "MATCH (c:Customer {name: $name})-[:OPENED]->(t:Ticket) WHERE t.opened_at >= localdatetime($start) AND t.opened_at < localdatetime($end) RETURN t.id AS ticket, t.subject AS subject, t.priority AS priority, t.status AS status ORDER BY t.opened_at, t.id LIMIT 30",
    [
        "What tickets did {name} open in {label}?",
        "Show support requests from {name} between {start} and {end_incl}.",
        "List {label} tickets for the customer {name}.",
    ],
    lambda x: cross(x.q(CUST_T), WINDOWS, x.rng),
)

shape(
    "resolution_time_by_priority",
    [S],
    0,
    "MATCH (t:Ticket) WHERE t.opened_at >= localdatetime($start) AND t.resolution_minutes IS NOT NULL RETURN t.priority AS priority, count(t) AS tickets, round(avg(t.resolution_minutes), 1) AS avg_minutes ORDER BY avg_minutes, priority",
    [
        "What is the average time to resolve a ticket per priority since {label}?",
        "How long do we take to close tickets of each priority, counting from {start}?",
        "Resolution time by priority for tickets opened after {start}?",
    ],
    lambda x: SINCE,
    n=5,
)

shape(
    "agent_open_load",
    [S],
    1,
    f"MATCH (t:Ticket)-[:HANDLED_BY]->(e:Employee) WHERE t.status IN {OPEN} RETURN e.name AS agent, e.active AS active, count(t) AS open_tickets ORDER BY open_tickets DESC, agent LIMIT $k",
    [
        "Which {k} agents have the most unresolved tickets?",
        "Who carries the heaviest open ticket load? Top {k} please.",
        "List the {k} employees with the most open tickets assigned.",
    ],
    lambda x: [{"k": k} for k in (3, 5, 10)],
    n=3,
)

shape(
    "tickets_per_month",
    [S],
    0,
    "MATCH (t:Ticket) WHERE t.opened_at >= localdatetime($start) AND t.opened_at < localdatetime($end) AND t.priority = $priority RETURN t.opened_at.month AS month, count(*) AS tickets ORDER BY month",
    [
        "How many {priority}-priority tickets came in each month of {label}?",
        "Month by month, what was the {priority} ticket volume in {label}?",
        "Show monthly counts of {priority} tickets for {label}.",
    ],
    lambda x: [
        {**w, "priority": p}
        for w in [w for w in WINDOWS if w["label"][0] == "Q"]
        for p in ("urgent", "high", "normal", "low")
    ],
    n=7,
)

shape(
    "unassigned_tickets",
    [S],
    1,
    "MATCH (t:Ticket) WHERE NOT (t)-[:HANDLED_BY]->(:Employee) RETURN t.id AS ticket, t.subject AS subject, t.priority AS priority, t.status AS status, t.opened_at AS opened_at ORDER BY t.opened_at DESC, t.id LIMIT 25",
    [
        "Which tickets have nobody assigned?",
        "Show tickets with no handler.",
        "List unowned tickets, newest first.",
        "What requests are sitting without an assignee?",
    ],
    None,
)

shape(
    "tickets_about_feature_by_status",
    [S, C],
    1,
    "MATCH (t:Ticket)-[:ABOUT_FEATURE]->(f:Feature {name: $feature}) RETURN t.status AS status, count(t) AS tickets ORDER BY tickets DESC, status",
    [
        "How many tickets mention {feature}, by status?",
        "Break down {feature} tickets by their current status.",
        "What is the ticket status mix for {feature}?",
    ],
    "MATCH (:Ticket)-[:ABOUT_FEATURE]->(f:Feature) RETURN DISTINCT f.name AS feature ORDER BY feature",
)

shape(
    "top_features_by_tickets",
    [S, C],
    2,
    "MATCH (t:Ticket)-[:ABOUT_FEATURE]->(f:Feature)<-[:HAS_FEATURE]-(p:Product {name: $product}) WHERE t.opened_at >= localdatetime($start) RETURN f.name AS feature, count(t) AS tickets ORDER BY tickets DESC, feature LIMIT 5",
    [
        "Which {product} features generate the most tickets since {label}?",
        "What are the top five ticket drivers in {product} since {start}?",
        "Rank {product} features by ticket volume from {start} onward.",
    ],
    lambda x: [
        {**s, "product": p["product"]}
        for p in x.q("MATCH (p:Product) RETURN p.name AS product ORDER BY p.id")
        for s in SINCE[:3]
    ],
)

shape(
    "ticket_thread",
    [S],
    1,
    "MATCH (t:Ticket {id: $id})-[:HAS_COMMENT]->(m:TicketComment) RETURN m.created_at AS at, m.author_type AS author_type, m.is_internal AS internal, m.body AS body ORDER BY m.created_at, m.id",
    [
        "Show the conversation on ticket {id}.",
        "What was said in {id}, in order?",
        "Give me the full comment thread for {id}.",
    ],
    "MATCH (t:Ticket)-[:HAS_COMMENT]->(m:TicketComment) WITH t, count(m) AS n WHERE n >= 4 RETURN t.id AS id ORDER BY t.id",
)

shape(
    "engineering_team_escalations",
    [S, E],
    3,
    "MATCH (t:Ticket)-[:HAS_COMMENT]->(m:TicketComment {is_internal: true})-[:WRITTEN_BY]->(e:Employee)-[:MEMBER_OF]->(tm:Team {name: $team}) RETURN t.id AS ticket, t.subject AS subject, t.priority AS priority, e.name AS engineer ORDER BY t.opened_at DESC, t.id LIMIT 20",
    [
        "Which tickets did engineers on the {team} team leave internal notes on?",
        "Show support tickets escalated to {team}, with the engineer who commented.",
        "What customer issues has {team} been pulled into?",
    ],
    "MATCH (:TicketComment {is_internal: true})-[:WRITTEN_BY]->(:Employee)-[:MEMBER_OF]->(tm:Team) RETURN DISTINCT tm.name AS team ORDER BY team",
)

shape(
    "agent_csat",
    [S],
    1,
    "MATCH (t:Ticket)-[:HANDLED_BY]->(e:Employee) WHERE t.csat IS NOT NULL AND t.opened_at >= localdatetime($start) WITH e, avg(t.csat) AS avg_csat, count(t) AS rated WHERE rated >= $min_rated RETURN e.name AS agent, round(avg_csat, 2) AS avg_csat, rated ORDER BY avg_csat DESC, rated DESC, e.id LIMIT 10",
    [
        "Who has the best customer satisfaction since {label}, among agents with at least {min_rated} rated tickets?",
        "Rank agents by average CSAT for tickets opened from {start}, minimum {min_rated} ratings.",
        "Top support people by satisfaction score after {start} (at least {min_rated} surveys).",
    ],
    lambda x: [{**s, "min_rated": m} for s in SINCE[:5] for m in (2, 4)],
)

shape(
    "slow_first_response",
    [C, S],
    1,
    "MATCH (c:Customer)-[:OPENED]->(t:Ticket) WHERE t.priority = $priority AND t.first_response_minutes > $minutes RETURN c.name AS customer, t.id AS ticket, t.first_response_minutes AS minutes ORDER BY t.first_response_minutes DESC, t.id LIMIT 20",
    [
        "Which {priority} tickets waited more than {minutes} minutes for a first reply?",
        "Show customers whose {priority} ticket took longer than {minutes} minutes to get a first response.",
        "List {priority} tickets with a first response slower than {minutes} minutes.",
    ],
    lambda x: [
        {"priority": p, "minutes": m}
        for p, m in (
            ("urgent", 30),
            ("urgent", 60),
            ("high", 120),
            ("high", 240),
            ("normal", 480),
            ("normal", 900),
            ("low", 1200),
        )
    ],
    n=7,
)

shape(
    "open_tickets_for_segment",
    [C, S],
    1,
    f"MATCH (c:Customer)-[:OPENED]->(t:Ticket) WHERE c.segment = $segment AND t.priority = $priority AND t.status IN {OPEN} RETURN c.name AS customer, c.arr AS arr, t.id AS ticket, t.subject AS subject ORDER BY c.arr DESC, t.id LIMIT 20",
    [
        "Which {segment} customers have an open {priority} ticket?",
        "Show unresolved {priority}-priority tickets from {segment} accounts, biggest first.",
        "Who in the {segment} segment is waiting on us with a {priority} issue?",
    ],
    f"MATCH (c:Customer)-[:OPENED]->(t:Ticket) WHERE t.status IN {OPEN} RETURN DISTINCT c.segment AS segment, t.priority AS priority ORDER BY segment, priority",
)

shape(
    "tickets_by_segment_window",
    [C, S],
    1,
    "MATCH (c:Customer)-[:OPENED]->(t:Ticket) WHERE t.opened_at >= localdatetime($start) AND t.opened_at < localdatetime($end) RETURN c.segment AS segment, count(t) AS tickets, count(DISTINCT c) AS customers ORDER BY tickets DESC, segment",
    [
        "How many tickets did each segment open in {label}?",
        "Ticket volume by customer segment between {start} and {end_incl}?",
        "Which segment generated the most support load in {label}?",
    ],
    lambda x: WINDOWS,
    n=6,
)

shape(
    "sla_slow_by_team",
    [S],
    2,
    "MATCH (t:Ticket)-[:HANDLED_BY]->(e:Employee)-[:MEMBER_OF]->(tm:Team) WHERE t.priority = $priority AND t.resolution_minutes > $minutes RETURN tm.name AS team, count(t) AS tickets ORDER BY tickets DESC, team",
    [
        "Per support team, how many {priority} tickets took longer than {minutes} minutes to resolve?",
        "Which team has the most {priority} tickets over {minutes} minutes?",
        "Count {priority} tickets slower than {minutes} minutes, by team.",
    ],
    lambda x: [
        {"priority": p, "minutes": m}
        for p, m in (
            ("urgent", 240),
            ("urgent", 480),
            ("high", 720),
            ("high", 1440),
            ("normal", 2880),
            ("low", 5760),
        )
    ],
    n=6,
)

shape(
    "customers_by_feature_tickets",
    [C, S],
    2,
    "MATCH (c:Customer)-[:OPENED]->(t:Ticket)-[:ABOUT_FEATURE]->(f:Feature {name: $feature}) WHERE t.opened_at >= localdatetime($start) RETURN c.name AS customer, c.segment AS segment, count(t) AS tickets ORDER BY tickets DESC, customer LIMIT 10",
    [
        "Which customers complained most about {feature} since {label}?",
        "Who opened the most tickets on {feature} after {start}?",
        "Top accounts by {feature} tickets from {start}.",
    ],
    lambda x: [
        {**s, "feature": f["feature"]}
        for f in x.q(
            "MATCH (:Ticket)-[:ABOUT_FEATURE]->(f:Feature) WITH f, count(*) AS n WHERE n >= 5 RETURN f.name AS feature ORDER BY f.id"
        )
        for s in SINCE[:2]
    ],
)

# ------------------------------------------------------------------ cross-area
shape(
    "customers_hit_by_incident",
    [E, S, C],
    2,
    "MATCH (i:Incident {id: $id})<-[:LINKED_TO_INCIDENT]-(t:Ticket)<-[:OPENED]-(c:Customer) RETURN c.name AS customer, c.segment AS segment, count(t) AS tickets ORDER BY tickets DESC, customer LIMIT 25",
    [
        "Which customers wrote in about incident {id}?",
        "Who was affected by {id}, judging by tickets linked to it?",
        "List the customers behind the tickets attached to {id}.",
    ],
    "MATCH (i:Incident)<-[:LINKED_TO_INCIDENT]-(t:Ticket) WITH i, count(t) AS n WHERE n >= 2 RETURN i.id AS id ORDER BY i.id",
)

shape(
    "arr_exposed_by_incident",
    [E, S, C],
    2,
    "MATCH (i:Incident {id: $id})<-[:LINKED_TO_INCIDENT]-(:Ticket)<-[:OPENED]-(c:Customer) WITH DISTINCT c RETURN count(c) AS customers, round(sum(c.arr), 2) AS arr_exposed",
    [
        "How much ARR belongs to customers who reported incident {id}?",
        "What revenue is tied to the customers affected by {id}?",
        "Size the commercial impact of {id}: customers and ARR.",
    ],
    "MATCH (i:Incident)<-[:LINKED_TO_INCIDENT]-(t:Ticket) WITH i, count(t) AS n WHERE n >= 2 RETURN i.id AS id ORDER BY i.id",
)

shape(
    "incidents_for_customer",
    [C, S, E],
    3,
    "MATCH (c:Customer {name: $name})-[:OPENED]->(:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident)-[:AFFECTS]->(s:Service) RETURN DISTINCT i.id AS incident, i.severity AS severity, s.name AS service ORDER BY i.id, s.name",
    [
        "Which incidents has {name} been caught up in, and which services were hit?",
        "Show outages that {name} raised tickets about.",
        "What incident history does {name} have through its tickets?",
    ],
    "MATCH (c:Customer)-[:OPENED]->(:Ticket)-[:LINKED_TO_INCIDENT]->(:Incident) RETURN DISTINCT c.name AS name ORDER BY name",
)

shape(
    "incidents_caused_by_service_deploys",
    [E],
    2,
    "MATCH (i:Incident)-[:CAUSED_BY]->(d:Deployment)-[:OF_SERVICE]->(s:Service {name: $service}) RETURN i.id AS incident, i.severity AS severity, d.version AS version, d.deployed_at AS deployed_at ORDER BY i.started_at, i.id",
    [
        "Which incidents were caused by deployments of {service}?",
        "Show the bad releases of {service} that led to incidents.",
        "What went wrong after {service} was deployed?",
    ],
    "MATCH (:Incident)-[:CAUSED_BY]->(:Deployment)-[:OF_SERVICE]->(s:Service) RETURN DISTINCT s.name AS service ORDER BY service",
)

shape(
    "services_most_incidents",
    [E],
    1,
    "MATCH (i:Incident)-[:AFFECTS]->(s:Service) WHERE i.started_at >= localdatetime($start) RETURN s.name AS service, count(i) AS incidents ORDER BY incidents DESC, service LIMIT $k",
    [
        "Which {k} services were hit by the most incidents since {label}?",
        "Top {k} most incident-prone services from {start} onward?",
        "Rank the {k} services with the most outages after {start}.",
    ],
    lambda x: [{**s, "k": k} for s in SINCE[:4] for k in (3, 5)],
)

shape(
    "incidents_by_severity_window",
    [E],
    0,
    "MATCH (i:Incident) WHERE i.started_at >= localdatetime($start) AND i.started_at < localdatetime($end) RETURN i.severity AS severity, count(i) AS incidents ORDER BY severity",
    [
        "How many incidents of each severity did we have in {label}?",
        "Severity breakdown of incidents between {start} and {end_incl}?",
        "Count incidents by severity for {label}.",
    ],
    lambda x: WINDOWS,
    n=6,
)

shape(
    "services_without_owner",
    [E],
    1,
    "MATCH (s:Service) WHERE NOT (s)<-[:OWNS]-(:Team) RETURN s.name AS service, s.tier AS tier, s.lifecycle AS lifecycle, s.description AS description ORDER BY s.id",
    [
        "Which services have no owning team?",
        "List orphaned services nobody owns.",
        "Are there services without an owner team?",
        "Show services that are not assigned to any team.",
    ],
    None,
)

shape(
    "orphan_service_incidents",
    [E],
    2,
    "MATCH (s:Service) WHERE NOT (s)<-[:OWNS]-(:Team) OPTIONAL MATCH (s)<-[:AFFECTS]-(i:Incident) RETURN s.name AS service, count(i) AS incidents ORDER BY incidents DESC, service",
    [
        "How many incidents have hit services that have no owner?",
        "Do unowned services cause outages? Count incidents per orphaned service.",
        "Incident count for each service without an owning team?",
    ],
    None,
)

shape(
    "services_without_runbook",
    [E],
    1,
    "MATCH (s:Service) WHERE s.tier = $tier AND NOT (s)<-[:DOCUMENTS]-(:Doc {kind: 'runbook'}) RETURN s.name AS service, s.lifecycle AS lifecycle ORDER BY s.id LIMIT 30",
    [
        "Which tier {tier} services have no runbook?",
        "List tier-{tier} services missing a runbook.",
        "Where are we lacking a runbook among tier {tier} services?",
    ],
    "MATCH (s:Service) RETURN DISTINCT s.tier AS tier ORDER BY tier",
    n=4,
)

shape(
    "downstream_dependents",
    [E],
    3,
    "MATCH (a:Service)-[:DEPENDS_ON*1..3]->(b:Service {name: $service}) RETURN DISTINCT a.name AS dependent, a.tier AS tier ORDER BY a.tier, a.name LIMIT 40",
    [
        "Which services depend on {service}, directly or indirectly?",
        "What breaks downstream if {service} fails?",
        "List everything that sits on top of {service} within three dependency hops.",
    ],
    "MATCH (a:Service)-[:DEPENDS_ON]->(b:Service) WITH b, count(a) AS n WHERE n >= 2 RETURN b.name AS service ORDER BY b.id",
)

shape(
    "shortest_dependency_chain",
    [E],
    6,
    "MATCH p = shortestPath((a:Service {name: $from_service})-[:DEPENDS_ON*..6]->(b:Service {name: $to_service})) RETURN [n IN nodes(p) | n.name] AS chain, length(p) AS hops",
    [
        "What is the shortest dependency chain from {from_service} to {to_service}?",
        "How does {from_service} reach {to_service} through dependencies?",
        "Trace the shortest path of dependencies between {from_service} and {to_service}.",
    ],
    "MATCH (a:Service)-[:DEPENDS_ON*2..4]->(b:Service) RETURN DISTINCT a.name AS from_service, b.name AS to_service ORDER BY from_service, to_service LIMIT 400",
)

shape(
    "customers_exposed_to_service",
    [E, C],
    7,
    "MATCH (x:Service {name: $service})<-[:DEPENDS_ON*0..2]-(s:Service)-[:IMPLEMENTS]->(f:Feature)<-[:HAS_FEATURE]-(p:Product)<-[:FOR_PRODUCT]-(:Subscription {status: 'active'})<-[:HAS_SUBSCRIPTION]-(c:Customer) WITH DISTINCT c RETURN c.name AS customer, c.segment AS segment, c.arr AS arr ORDER BY c.arr DESC, c.id LIMIT 15",
    [
        "Which active customers rely on products whose features run on {service}, directly or through two layers of dependents?",
        "If {service} went down, which paying customers could notice? Biggest first.",
        "List the largest customers exposed to a failure of {service}.",
    ],
    "MATCH (s:Service)-[:IMPLEMENTS]->(:Feature) RETURN DISTINCT s.name AS service ORDER BY service",
    n=7,
)

shape(
    "services_implementing_feature",
    [E, C],
    2,
    "MATCH (f:Feature {name: $feature})<-[:IMPLEMENTS]-(s:Service) OPTIONAL MATCH (s)<-[:OWNS]-(t:Team) RETURN s.name AS service, t.name AS team ORDER BY s.id",
    [
        "Which services implement {feature}, and who owns them?",
        "Who is responsible for the code behind {feature}?",
        "Show the services and owning teams for {feature}.",
    ],
    "MATCH (f:Feature)<-[:IMPLEMENTS]-(:Service) RETURN DISTINCT f.name AS feature ORDER BY feature",
)

shape(
    "features_without_service",
    [C, E],
    2,
    "MATCH (p:Product {name: $product})-[:HAS_FEATURE]->(f:Feature) WHERE f.status = $status AND NOT (f)<-[:IMPLEMENTS]-(:Service) RETURN p.name AS product, f.name AS feature ORDER BY f.id",
    [
        "Which {status} {product} features are not implemented by any service?",
        "List {status} features of {product} with no backing service.",
        "Are there {status} features in {product} that nobody runs code for?",
    ],
    lambda x: grid(
        status=["planned", "ga", "beta"],
        product=[r["name"] for r in x.q("MATCH (p:Product) RETURN p.name AS name ORDER BY p.id")],
    ),
    n=4,
)

shape(
    "deployments_in_window",
    [E],
    1,
    "MATCH (d:Deployment)-[:OF_SERVICE]->(s:Service {name: $service}) WHERE d.deployed_at >= localdatetime($start) AND d.deployed_at < localdatetime($end) RETURN d.version AS version, d.deployed_at AS deployed_at, d.status AS status, d.environment AS environment ORDER BY d.deployed_at, d.id LIMIT 30",
    [
        "What was deployed to {service} in {label}?",
        "List {service} releases between {start} and {end_incl}.",
        "Show the deployment history of {service} for {label}.",
    ],
    lambda x: cross(
        x.q(
            "MATCH (d:Deployment)-[:OF_SERVICE]->(s:Service) WITH s, count(d) AS n WHERE n >= 8 RETURN s.name AS service ORDER BY s.id"
        ),
        WINDOWS,
        x.rng,
    ),
)

shape(
    "failed_deploys_by_team",
    [E],
    2,
    "MATCH (d:Deployment)-[:OF_SERVICE]->(s:Service)<-[:OWNS]-(t:Team) WHERE d.status = $status AND d.environment = 'production' AND d.deployed_at >= localdatetime($start) RETURN t.name AS team, count(d) AS deployments ORDER BY deployments DESC, team LIMIT 10",
    [
        "Which teams had the most {status} production deployments since {label}?",
        "Count {status} prod deployments per owning team from {start}.",
        "Which team's releases ended up {status} most often after {start}?",
    ],
    lambda x: [{**s, "status": st} for s in SINCE[:4] for st in ("failed", "rolled_back")],
)

shape(
    "on_call_for_service",
    [E],
    1,
    "MATCH (e:Employee)-[oc:ON_CALL_FOR]->(s:Service {name: $service}) RETURN e.name AS engineer, e.email AS email, e.active AS active, oc.since AS since ORDER BY oc.since, e.id",
    [
        "Who is on call for {service}?",
        "Which engineers carry the pager for {service}?",
        "Give me the on-call rotation of {service}.",
    ],
    "MATCH (:Employee)-[:ON_CALL_FOR]->(s:Service) RETURN DISTINCT s.name AS service ORDER BY service",
)

shape(
    "manager_chain",
    [E],
    6,
    "MATCH p = (e:Employee {name: $name})-[:REPORTS_TO*1..6]->(m:Employee) RETURN m.name AS manager, m.role AS role, length(p) AS level ORDER BY level",
    [
        "Who is in {name}'s management chain?",
        "Walk me up the reporting line from {name} to the CEO.",
        "Which managers sit above {name}?",
    ],
    "MATCH (e:Employee)-[:REPORTS_TO*3..4]->(:Employee) RETURN DISTINCT e.name AS name ORDER BY name LIMIT 300",
)

shape(
    "on_call_management_line",
    [E],
    3,
    "MATCH (e:Employee)-[:ON_CALL_FOR]->(:Service {name: $service}) MATCH (e)-[:REPORTS_TO]->(m:Employee)-[:REPORTS_TO]->(d:Employee) RETURN e.name AS engineer, m.name AS manager, d.name AS director ORDER BY e.id",
    [
        "Who manages the people on call for {service}, and who is their director?",
        "Escalation line for the {service} on-call engineers?",
        "For {service}, show each on-call engineer with their manager and skip-level.",
    ],
    "MATCH (:Employee)-[:ON_CALL_FOR]->(s:Service) RETURN DISTINCT s.name AS service ORDER BY service",
)

shape(
    "departed_with_open_tickets",
    [S, E],
    1,
    f"MATCH (t:Ticket)-[:HANDLED_BY]->(e:Employee {{active: false}}) WHERE t.status IN {OPEN} RETURN e.name AS former_employee, e.left_on AS left_on, count(t) AS open_tickets ORDER BY open_tickets DESC, former_employee",
    [
        "Which tickets are still assigned to people who left the company?",
        "Who has departed but still holds open tickets?",
        "Show unresolved tickets stranded with former employees, counted per person.",
    ],
    None,
)

shape(
    "departed_on_call",
    [E],
    1,
    "MATCH (e:Employee {active: false})-[:ON_CALL_FOR]->(s:Service) RETURN e.name AS former_employee, e.left_on AS left_on, s.name AS service, s.tier AS tier ORDER BY s.tier, s.id",
    [
        "Is anyone who left still on call for a service?",
        "Which services still list a departed engineer in the rotation?",
        "Show on-call assignments held by former employees.",
    ],
    None,
)

shape(
    "reports_of_departed_manager",
    [E],
    1,
    "MATCH (e:Employee)-[:REPORTS_TO]->(m:Employee {active: false}) WHERE e.active = true RETURN e.name AS employee, m.name AS former_manager, m.left_on AS left_on ORDER BY m.left_on, e.id",
    [
        "Who still reports to a manager who has left?",
        "Which active employees have a departed manager?",
        "List people whose reporting line ends at a vacant seat.",
    ],
    None,
)

shape(
    "deploy_incident_ticket_chain",
    [E, S],
    3,
    "MATCH (s:Service)<-[:OF_SERVICE]-(d:Deployment)<-[:CAUSED_BY]-(i:Incident)<-[:LINKED_TO_INCIDENT]-(t:Ticket) WHERE d.deployed_at >= localdatetime($start) AND d.deployed_at < localdatetime($end) RETURN d.id AS deployment, s.name AS service, d.version AS version, i.id AS incident, count(t) AS tickets ORDER BY tickets DESC, d.id LIMIT 10",
    [
        "Which deployments in {label} led to incidents that customers wrote in about, ranked by ticket count?",
        "Trace bad releases from {start} to {end_incl} through incidents to customer tickets.",
        "What deployments of {label} ended up generating the most support tickets?",
    ],
    lambda x: WINDOWS,
    n=6,
)

shape(
    "incident_commander_load",
    [E],
    1,
    "MATCH (i:Incident)-[:LED_BY]->(e:Employee) WHERE i.started_at >= localdatetime($start) RETURN e.name AS lead, count(i) AS incidents ORDER BY incidents DESC, lead LIMIT 10",
    [
        "Who led the most incidents since {label}?",
        "Which people were incident leads most often from {start}?",
        "Top incident commanders after {start}.",
    ],
    lambda x: SINCE,
    n=5,
)

shape(
    "mttr_by_severity",
    [E],
    0,
    "MATCH (i:Incident) WHERE i.status = 'resolved' AND i.started_at >= localdatetime($start) RETURN i.severity AS severity, count(i) AS incidents, round(avg(i.duration_minutes), 1) AS avg_minutes ORDER BY severity",
    [
        "What is the average time to resolve incidents of each severity since {label}?",
        "Mean incident duration by severity, counting from {start}?",
        "How long do incidents last on average, per severity, after {start}?",
    ],
    lambda x: SINCE,
    n=5,
)

shape(
    "incidents_without_postmortem",
    [E],
    2,
    "MATCH (i:Incident {severity: $severity, status: 'resolved'})-[:AFFECTS]->(s:Service) WHERE i.started_at >= localdatetime($start) AND NOT (i)-[:HAS_POSTMORTEM]->(:Doc) RETURN i.id AS incident, i.title AS title, i.started_at AS started_at, collect(s.name) AS services ORDER BY i.started_at DESC, i.id LIMIT 20",
    [
        "Which resolved {severity} incidents since {label} have no postmortem?",
        "List {severity} incidents from {start} onward that were never written up.",
        "Where is the postmortem for {severity} incidents after {start}? Show the ones missing.",
    ],
    lambda x: [{**s, "severity": sv} for s in SINCE[:5] for sv in ("SEV1", "SEV2", "SEV3", "SEV4")],
    n=7,
)

shape(
    "incidents_unknown_cause",
    [E],
    1,
    "MATCH (i:Incident {severity: $severity}) WHERE NOT (i)-[:CAUSED_BY]->(:Deployment) RETURN i.id AS incident, i.title AS title, i.started_at AS started_at ORDER BY i.started_at DESC, i.id LIMIT 20",
    [
        "Which {severity} incidents cannot be traced to a deployment?",
        "Show {severity} incidents with no known causing release.",
        "List {severity} outages that no deployment explains.",
    ],
    lambda x: [{"severity": s} for s in ("SEV1", "SEV2", "SEV3", "SEV4")],
    n=4,
)

shape(
    "csm_serious_incident_exposure",
    [C, S, E],
    4,
    "MATCH (e:Employee)<-[:ACCOUNT_MANAGER]-(c:Customer)-[:OPENED]->(:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident) WHERE i.severity = $severity RETURN e.name AS csm, count(DISTINCT c) AS customers, count(DISTINCT i) AS incidents ORDER BY customers DESC, csm LIMIT 10",
    [
        "Which account managers have the most customers hit by {severity} incidents?",
        "For {severity} incidents, which CSMs should be calling customers, ranked by affected accounts?",
        "Rank customer success managers by how many of their customers reported {severity} outages.",
    ],
    lambda x: [{"severity": s} for s in ("SEV1", "SEV2", "SEV3")],
    n=3,
)

shape(
    "team_services_and_repos",
    [E],
    2,
    "MATCH (t:Team {name: $team})-[:OWNS]->(s:Service)-[:HAS_REPO]->(r:Repo) RETURN s.name AS service, r.name AS repo, r.language AS language, r.archived AS archived ORDER BY s.id",
    [
        "What services and repos does the {team} team own?",
        "List the codebases behind {team}'s services.",
        "Which repositories does {team} look after through its services?",
    ],
    "MATCH (t:Team)-[:OWNS]->(:Service) RETURN t.name AS team ORDER BY t.id",
)

shape(
    "team_headcount_by_role",
    [E],
    1,
    "MATCH (e:Employee)-[:MEMBER_OF]->(t:Team {name: $team}) WHERE e.active = true RETURN e.role AS role, count(e) AS people ORDER BY people DESC, role",
    [
        "How many people on {team} hold each role?",
        "Break down the active {team} team by role.",
        "What is the current headcount per role in {team}?",
    ],
    "MATCH (t:Team) RETURN t.name AS team ORDER BY t.id",
)

shape(
    "tickets_on_team_services",
    [S, E],
    3,
    "MATCH (t:Ticket)-[:ABOUT_FEATURE]->(:Feature)<-[:IMPLEMENTS]-(s:Service)<-[:OWNS]-(tm:Team {name: $team}) WHERE t.opened_at >= localdatetime($start) RETURN s.name AS service, count(DISTINCT t) AS tickets ORDER BY tickets DESC, service LIMIT 10",
    [
        "Which of {team}'s services see the most customer tickets since {label}?",
        "Customer ticket load per {team} service from {start}?",
        "Where does {team} get the most support pressure after {start}?",
    ],
    lambda x: [
        {**s, "team": t["team"]}
        for t in x.q("MATCH (t:Team)-[:OWNS]->(:Service) RETURN t.name AS team ORDER BY t.id")
        for s in SINCE[:2]
    ],
)

shape(
    "archived_repo_services",
    [E],
    1,
    "MATCH (s:Service)-[:HAS_REPO]->(r:Repo {archived: true}) RETURN s.name AS service, s.lifecycle AS lifecycle, r.name AS repo ORDER BY s.id",
    [
        "Which services still point at an archived repository?",
        "List services whose source repo has been archived.",
        "Show services backed by archived code.",
    ],
    None,
)

shape(
    "stale_runbooks",
    [E],
    1,
    "MATCH (d:Doc {kind: 'runbook'})-[:DOCUMENTS]->(s:Service) WHERE d.updated_on < date($before) AND s.tier <= $max_tier RETURN s.name AS service, d.title AS runbook, d.updated_on AS updated_on ORDER BY d.updated_on, s.id LIMIT 20",
    [
        "Which runbooks for tier {max_tier} or lower services have not been updated since {before}?",
        "Show stale runbooks (older than {before}) on services up to tier {max_tier}.",
        "List runbooks last touched before {before} for critical services (tier <= {max_tier}).",
    ],
    lambda x: [
        {"before": b, "max_tier": t}
        for b in ("2023-06-01", "2024-01-01", "2024-09-01", "2025-06-01")
        for t in (1, 2)
    ],
)

shape(
    "runbooks_used_in_incidents",
    [E],
    2,
    "MATCH (i:Incident)-[:RESOLVED_USING]->(d:Doc)-[:DOCUMENTS]->(s:Service {name: $service}) RETURN d.title AS runbook, count(i) AS incidents ORDER BY incidents DESC, runbook",
    [
        "Which runbook was used to resolve {service} incidents?",
        "How often did the {service} runbook help close an incident?",
        "What documentation resolved outages on {service}?",
    ],
    "MATCH (:Incident)-[:RESOLVED_USING]->(:Doc)-[:DOCUMENTS]->(s:Service) RETURN DISTINCT s.name AS service ORDER BY service",
)

shape(
    "team_incident_counts",
    [E],
    2,
    "MATCH (tm:Team)-[:OWNS]->(s:Service)<-[:AFFECTS]-(i:Incident) WHERE i.started_at >= localdatetime($start) AND i.severity IN $severities RETURN tm.name AS team, count(DISTINCT i) AS incidents ORDER BY incidents DESC, team LIMIT 10",
    [
        "Which teams own the services behind the most {sev_label} incidents since {label}?",
        "Rank teams by {sev_label} incidents on their services from {start}.",
        "Where do {sev_label} incidents land most often after {start}, by owning team?",
    ],
    lambda x: [
        {**s, "severities": sv, "sev_label": lab}
        for s in SINCE[:3]
        for sv, lab in (
            (["SEV1", "SEV2"], "SEV1 or SEV2"),
            (["SEV3", "SEV4"], "minor (SEV3 or SEV4)"),
        )
    ],
)

shape(
    "deployer_teams_of_incidents",
    [E],
    3,
    "MATCH (i:Incident)-[:CAUSED_BY]->(:Deployment)-[:DEPLOYED_BY]->(e:Employee)-[:MEMBER_OF]->(tm:Team) WHERE i.severity IN $severities RETURN tm.name AS team, count(i) AS incidents ORDER BY incidents DESC, team LIMIT 10",
    [
        "Which teams shipped the changes behind {sev_label} incidents?",
        "Count {sev_label} incidents by the team of the engineer who deployed the cause.",
        "Who deploys the releases that go on to cause {sev_label} incidents, by team?",
    ],
    lambda x: [
        {"severities": ["SEV1", "SEV2"], "sev_label": "SEV1 or SEV2"},
        {"severities": ["SEV1", "SEV2", "SEV3"], "sev_label": "SEV1, SEV2 or SEV3"},
        {"severities": ["SEV3", "SEV4"], "sev_label": "minor (SEV3 or SEV4)"},
    ],
    n=3,
)

shape(
    "segment_incident_reporters",
    [C, S, E],
    3,
    "MATCH (c:Customer)-[:OPENED]->(t:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident) WHERE c.segment = $segment AND i.severity = $severity RETURN c.name AS customer, count(DISTINCT i) AS incidents, count(t) AS tickets ORDER BY tickets DESC, customer LIMIT 15",
    [
        "Which {segment} customers raised tickets about {severity} incidents?",
        "Show {segment} accounts tied to {severity} outages through their tickets.",
        "Among {segment} customers, who reported {severity} incidents the most?",
    ],
    lambda x: grid(
        segment=["Enterprise", "Mid-Market", "SMB", "Startup"], severity=["SEV1", "SEV2", "SEV3"]
    ),
    n=7,
)

shape(
    "invoice_status_by_segment",
    [C],
    3,
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice) WHERE i.issued_on >= date($start) RETURN c.segment AS segment, i.status AS status, count(i) AS invoices ORDER BY segment, status",
    [
        "What does the invoice status mix look like per segment since {label}?",
        "Count invoices by segment and status issued from {start}.",
        "How are invoices doing per segment (paid, open, overdue) after {start}?",
    ],
    lambda x: SINCE[:5],
    n=5,
)

shape(
    "agents_handling_vip_incident_tickets",
    [S, E, C],
    3,
    "MATCH (e:Employee)<-[:HANDLED_BY]-(t:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident {severity: $severity}) RETURN e.name AS agent, count(t) AS tickets ORDER BY tickets DESC, agent LIMIT 10",
    [
        "Which agents handled the most tickets linked to {severity} incidents?",
        "Who worked the {severity} incident ticket backlog, by volume?",
        "Rank support staff by tickets attached to {severity} incidents.",
    ],
    lambda x: [{"severity": s} for s in ("SEV1", "SEV2", "SEV3")],
    n=3,
)

# ------------------------------------------------------------------ not answerable (need data this graph does not hold)
# (template, kind of parameter to draw, what is missing)
UNANSWERABLE = [
    (
        "What is the net promoter score of {name}?",
        "customer",
        "no NPS or survey scores per customer (only per-ticket csat)",
    ),
    (
        "How much did {name} pay in sales tax last year?",
        "customer",
        "invoices carry no tax breakdown",
    ),
    (
        "Who is the legal signatory on the contract for {name}?",
        "customer",
        "no contract or legal entity data",
    ),
    (
        "What discount percentage was negotiated with {name}?",
        "customer",
        "discounts are not stored on subscriptions or customers",
    ),
    ("Which competitor is {name} evaluating?", "customer", "no competitive intelligence data"),
    (
        "How many monthly active users does {name} have in {feature}?",
        "customer+feature",
        "no product usage telemetry",
    ),
    ("What is the salary of {emp}?", "employee", "no compensation data"),
    ("What was {emp}'s last performance review rating?", "employee", "no performance review data"),
    ("How many vacation days has {emp} taken this year?", "employee", "no leave records"),
    (
        "Which pull requests did {emp} merge last month?",
        "employee",
        "no pull request or commit author data",
    ),
    (
        "What is the CPU utilisation of {service} during its last incident?",
        "service",
        "no metrics or time series",
    ),
    (
        "How much does it cost per month to run {service} in the cloud?",
        "service",
        "no cloud cost data",
    ),
    ("What is the p99 latency of {service}?", "service", "no latency metrics"),
    (
        "Which Kubernetes cluster does {service} run in?",
        "service",
        "no infrastructure placement data",
    ),
    (
        "How many lines of code did {team} write last quarter?",
        "team",
        "only repo size, no per-team commit history",
    ),
    ("What is the {team} team's budget for next year?", "team", "no budget data"),
    (
        "What is the sentiment of the comments on ticket {ticket}?",
        "ticket",
        "no sentiment scores are stored",
    ),
    (
        "Which customer is most likely to churn next quarter?",
        "none",
        "no predictive scores; only historical status",
    ),
    ("What is our forecast ARR for next year?", "none", "no forecasts or pipeline data"),
    (
        "How many sales leads came in from the website last month?",
        "none",
        "no sales or marketing data",
    ),
    ("Which of our customers are also customers of a competitor?", "none", "no competitor data"),
    (
        "What was our headcount in the sales department on 1 January 2025?",
        "none",
        "no sales department and no historical headcount snapshots",
    ),
    (
        "What is the total cost of the {incident} outage in lost revenue?",
        "incident",
        "no revenue loss or SLA credit data",
    ),
    (
        "Who approved the deployment {deployment}?",
        "deployment",
        "no approval or change-management records",
    ),
    (
        "What was the commit message for deployment {deployment}?",
        "deployment",
        "no commit-level data",
    ),
    (
        "Which customers have signed a data processing agreement?",
        "none",
        "no legal or compliance documents about customers",
    ),
    (
        "What is the average contract length in years for Enterprise customers?",
        "none",
        "subscriptions have start and renewal dates but no contract term",
    ),
    (
        "Which features did {name} enable in their admin console?",
        "customer",
        "no feature-flag or configuration data",
    ),
    (
        "What time zone is the on-call engineer for {service} in?",
        "service",
        "employees have an office, not a time zone or shift schedule",
    ),
    (
        "How many support calls did we take by phone last week, with call durations?",
        "none",
        "tickets record the channel but not call duration",
    ),
    ("Show the org chart budget owner for {team}.", "team", "no budget owner data"),
    ("Which employees speak Spanish?", "none", "no language skills data"),
]
