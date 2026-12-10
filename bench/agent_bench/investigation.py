# ruff: noqa: E501
# (Cypher statements and fact sentences are data; the lines stay whole so they read as written.)
"""The investigation set: multi-step tasks on the demo company graph, each with a rubric of
checkable facts, and the follow-on tasks an agent meets after an earlier investigation.

Every rubric fact carries the read-only Cypher that derives it (`gold_cypher`, `gold_params`)
and the value it returned on the store `shuttle demo setup` builds (`gold_value`). The sets in
`sets/investigation.jsonl` and `sets/investigation_followon.jsonl` are generated from the
definitions below by `python -m agent_bench build-investigation`; `python -m agent_bench gold`
re-runs every statement and fails when a value differs.

A gold value is normalised from the rows the statement returns: one row and one column gives a
scalar; one column gives a list; one row gives an object keyed by column; otherwise a list of
row lists. Floats are rounded to 2 decimals in the statements and dates are ISO strings.
`fact_template` holds the sentence with `{v}` (scalar, list) or `{column}` (object) slots that
are filled from the gold value; `fact` is the rendered sentence. Re-rendering a template from a
recomputed value gives the rubric for a changed store (the stale-finding probe).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

SEGS = ["Enterprise", "Mid-Market", "SMB", "Startup"]
SEV = ["SEV1", "SEV2", "SEV3", "SEV4"]
PRODUCTS = [
    "Larkspur Flow",
    "Larkspur Insight",
    "Larkspur Pulse",
    "Larkspur Relay",
    "Larkspur Vault",
]

# ------------------------------------------------------------------------ value handling


def normalize_rows(rows: list[dict]) -> Any:
    """Rows from a gold statement to a gold value (see the module docstring)."""
    if not rows:
        return []
    cols = list(rows[0])
    if len(rows) == 1 and len(cols) == 1:
        return rows[0][cols[0]]
    if len(cols) == 1:
        return [r[cols[0]] for r in rows]
    if len(rows) == 1:
        return dict(rows[0])
    return [[r[c] for c in cols] for r in rows]


def _num(v: float) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def fmt_leaf(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return _num(v)
    return str(v)


def fmt_value(v: Any) -> str:
    if isinstance(v, list):
        if v and isinstance(v[0], list):
            return "; ".join(" / ".join(fmt_leaf(x) for x in row) for row in v)
        return ", ".join(fmt_leaf(x) for x in v)
    return fmt_leaf(v)


def render(template: str, value: Any) -> str:
    """The rubric sentence for a template and a gold value."""
    if isinstance(value, dict):
        slots = {k: fmt_leaf(x) for k, x in value.items()}
        try:
            return template.format(**slots)
        except KeyError:  # a one-row list result (normalised to an object): use the {v} slot
            return template.format(v=fmt_value([list(value.values())]))
    return template.format(v=fmt_value(value))


def same_value(a: Any, b: Any) -> bool:
    """Gold equality: numbers within 1e-6 relative, lists order-insensitive."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return False
        rest = list(b)
        for x in a:
            for i, y in enumerate(rest):
                if same_value(x, y):
                    del rest[i]
                    break
            else:
                return False
        return True
    return a == b


def leaves(v: Any) -> list[Any]:
    if isinstance(v, dict):
        return [x for item in v.values() for x in leaves(item)]
    if isinstance(v, list):
        return [x for item in v for x in leaves(item)]
    return [v]


def match_strings(value: Any) -> list[Any] | None:
    """The leaves a deterministic check may look for, or None when the value has a bare
    integer, a boolean or a short string (those could match by accident). Strings must be at
    least 4 characters; floats must have a fractional part or be at least 1000."""
    out = []
    for x in leaves(value):
        if isinstance(x, (bool, int)):
            return None
        if isinstance(x, float):
            if not (x != int(x) or abs(x) >= 1000):
                return None
        elif not isinstance(x, str) or len(x) < 4:
            return None
        out.append(x)
    return out or None


def _norm_text(text: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    return " ".join(text.casefold().split())


def _has_number(text: str, x: float) -> bool:
    whole, _, frac = f"{x:.2f}".partition(".")
    frac = frac.rstrip("0")
    pattern = re.escape(whole) + (r"\." + frac + r"0*" if frac else r"(?:\.0+)?")
    return re.search(r"(?<![\d.])" + pattern + r"(?!\d|\.\d)", text) is not None


def string_check(value: Any, text: str) -> bool | None:
    """True when every match string of the gold value occurs in `text`; None when the value
    does not allow a string check (the model has to judge)."""
    wanted = match_strings(value)
    if wanted is None:
        return None
    hay = _norm_text(text)
    for x in wanted:
        ok = _has_number(hay, x) if isinstance(x, float) else _norm_text(x) in hay
        if not ok:
            return False
    return True


# --------------------------------------------------------------------------------- facts


def fact(fid: str, template: str, cypher: str, params: dict | None = None) -> dict:
    return {
        "id": fid,
        "fact_template": template,
        "gold_cypher": " ".join(cypher.split()),
        "gold_params": params or {},
    }


def sp(label: str) -> str:
    """`label` as a prefix: "SMB " or "" for the unscoped case."""
    return f"{label} " if label else ""


def task(tid: str, title: str, question: str, facts: list[dict]) -> dict:
    return {"id": tid, "title": title, "question": question, "facts": facts}


# ------------------------------------------------------------------------------ I01 churn

_RISK = """MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs
AND EXISTS { MATCH (c)-[:OPENED]->(t:Ticket) WHERE t.status IN ['open','pending','escalated'] }
AND EXISTS { MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(:Invoice {status:'overdue'}) }"""


def churn_facts(p: str, segs: list[str]) -> list[dict]:
    a = {"segs": segs}
    return [
        fact(
            f"{p}.names",
            "The at-risk customers are {v}.",
            _RISK + " RETURN c.name AS name ORDER BY name",
            a,
        ),
        fact(
            f"{p}.arr",
            "The at-risk customers' combined ARR is {v}.",
            _RISK + " RETURN round(sum(c.arr), 2) AS arr",
            a,
        ),
        fact(
            f"{p}.overdue",
            "Overdue invoice amount per at-risk customer: {v}.",
            _RISK
            + """ MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'})
            RETURN c.name AS name, round(sum(i.amount), 2) AS amount ORDER BY name""",
            a,
        ),
        fact(
            f"{p}.tickets",
            "Unresolved (open, pending or escalated) tickets per at-risk customer: {v}.",
            _RISK
            + """ MATCH (c)-[:OPENED]->(t:Ticket) WHERE t.status IN ['open','pending','escalated']
            RETURN c.name AS name, count(t) AS n ORDER BY name""",
            a,
        ),
    ]


# ------------------------------------------------------------------------------ I02 spike

_MONTH = "t.opened_at >= localdatetime($start) AND t.opened_at < localdatetime($end)"


def spike_facts(p: str, month: str, params: dict, label: str, prev_label: str) -> list[dict]:
    a = dict(params)
    return [
        fact(
            f"{p}.count",
            f"{{n}} tickets were opened in {label}, against {{prev}} in {prev_label}.",
            f"""MATCH (t:Ticket) WHERE {_MONTH} WITH count(t) AS n
            MATCH (u:Ticket) WHERE u.opened_at >= localdatetime($pstart) AND u.opened_at < localdatetime($start)
            RETURN n, count(u) AS prev""",
            a,
        ),
        fact(
            f"{p}.incident",
            f"The incident with the most tickets opened in {label} linked to it is {{id}} "
            "({title}, {severity}) with {n} tickets.",
            f"""MATCH (t:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident) WHERE {_MONTH}
            RETURN i.id AS id, i.title AS title, i.severity AS severity, count(t) AS n
            ORDER BY n DESC, id LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.linked",
            f"{{linked}} of the {{total}} tickets opened in {label} are linked to an incident.",
            f"""MATCH (t:Ticket) WHERE {_MONTH}
            RETURN count(t) AS total, sum(CASE WHEN EXISTS {{ MATCH (t)-[:LINKED_TO_INCIDENT]->(:Incident) }}
            THEN 1 ELSE 0 END) AS linked""",
            a,
        ),
        fact(
            f"{p}.product",
            f"The product with the most tickets opened in {label} is {{product}} ({{n}}), "
            f"against {{prev}} in {prev_label}.",
            f"""MATCH (t:Ticket)-[:ABOUT_PRODUCT]->(p:Product) WHERE {_MONTH}
            WITH p, count(t) AS n ORDER BY n DESC, p.name LIMIT 1
            OPTIONAL MATCH (u:Ticket)-[:ABOUT_PRODUCT]->(p) WHERE u.opened_at >= localdatetime($pstart) AND u.opened_at < localdatetime($start)
            RETURN p.name AS product, n, count(u) AS prev""",
            a,
        ),
    ]


def spike_cause_fact(p: str, params: dict, label: str) -> dict:
    return fact(
        f"{p}.cause",
        f"The top incident of {label} was caused by deployment {{deployment}} (version "
        "{version}, status {status}) of {service}, deployed by {deployer}.",
        f"""MATCH (t:Ticket)-[:LINKED_TO_INCIDENT]->(i:Incident) WHERE {_MONTH}
        WITH i, count(t) AS n ORDER BY n DESC, i.id LIMIT 1
        MATCH (i)-[:CAUSED_BY]->(d:Deployment)-[:DEPLOYED_BY]->(e:Employee)
        MATCH (d)-[:OF_SERVICE]->(s:Service)
        RETURN d.id AS deployment, d.version AS version, d.status AS status, s.name AS service,
        e.name AS deployer""",
        params,
    )


OCT = {
    "start": "2026-10-01T00:00:00",
    "end": "2026-11-01T00:00:00",
    "pstart": "2026-09-01T00:00:00",
}
APR = {
    "start": "2026-04-01T00:00:00",
    "end": "2026-05-01T00:00:00",
    "pstart": "2026-03-01T00:00:00",
}

# ------------------------------------------------------------------------------ I03 SPOF

_BEHIND = """MATCH (c:Customer {status:'active'}) WHERE c.plan_tier = $tier AND c.segment IN $segs
MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription {status:'active'})-[:FOR_PRODUCT]->(:Product)-[:HAS_FEATURE]->(:Feature)<-[:IMPLEMENTS]-(s:Service)
WITH s, count(DISTINCT c) AS nc
OPTIONAL MATCH (e:Employee)-[:ON_CALL_FOR]->(s)
WITH s, nc, count(DISTINCT e) AS oc"""


def spof_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"tier": "enterprise", "segs": segs}
    return [
        fact(
            f"{p}.customers",
            f"The active {label} customers are {{v}}.",
            "MATCH (c:Customer {status:'active'}) WHERE c.plan_tier = $tier AND c.segment IN $segs RETURN c.name AS name ORDER BY name",
            a,
        ),
        fact(
            f"{p}.services",
            "{v} distinct services implement features of the products those customers have active subscriptions to.",
            _BEHIND + " RETURN count(s) AS n",
            a,
        ),
        fact(
            f"{p}.single",
            "The services behind those products with exactly one on-call engineer are {v}.",
            _BEHIND + " WHERE oc = 1 RETURN s.name AS name ORDER BY name",
            a,
        ),
        fact(
            f"{p}.shared",
            "The single-on-call services that sit behind the products of every one of those customers are {v}.",
            """MATCH (k:Customer {status:'active'}) WHERE k.plan_tier = $tier AND k.segment IN $segs WITH count(k) AS total
            MATCH (c:Customer {status:'active'}) WHERE c.plan_tier = $tier AND c.segment IN $segs
            MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription {status:'active'})-[:FOR_PRODUCT]->(:Product)-[:HAS_FEATURE]->(:Feature)<-[:IMPLEMENTS]-(s:Service)
            WITH total, s, count(DISTINCT c) AS nc WHERE nc = total
            OPTIONAL MATCH (e:Employee)-[:ON_CALL_FOR]->(s)
            WITH s, count(DISTINCT e) AS oc WHERE oc = 1
            RETURN s.name AS name ORDER BY name""",
            a,
        ),
        fact(
            f"{p}.incidents",
            "Among the single-on-call services, {name} has been affected by the most incidents ({n}).",
            _BEHIND
            + """ WHERE oc = 1 OPTIONAL MATCH (s)<-[:AFFECTS]-(i:Incident)
            RETURN s.name AS name, count(i) AS n ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
    ]


# ----------------------------------------------------------------------- I04 revenue


def revenue_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"segs": segs}
    return [
        fact(
            f"{p}.arr",
            f"The ARR column of active {sp(label)}customers sums to {{v}}.",
            "MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs RETURN round(sum(c.arr), 2) AS arr",
            a,
        ),
        fact(
            f"{p}.mrr12",
            f"Twelve times the MRR of active subscriptions of {sp(label)}customers is {{v}}, which equals that ARR figure.",
            """MATCH (c:Customer {status:'active'})-[:HAS_SUBSCRIPTION]->(s:Subscription {status:'active'})
            WHERE c.segment IN $segs RETURN round(12 * sum(s.mrr), 2) AS v""",
            a,
        ),
        fact(
            f"{p}.peak",
            f"Peak ARR summed over all {sp(label)}customers (including churned) is {{peak}}, which is {{gap}} above current ARR.",
            """MATCH (c:Customer) WHERE c.segment IN $segs
            RETURN round(sum(c.peak_arr), 2) AS peak, round(sum(c.peak_arr) - sum(c.arr), 2) AS gap""",
            a,
        ),
        fact(
            f"{p}.contraction",
            f"{{n}} active {sp(label)}customers are below their peak ARR, by {{lost}} in total.",
            """MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs AND c.arr < c.peak_arr
            RETURN count(c) AS n, round(sum(c.peak_arr - c.arr), 2) AS lost""",
            a,
        ),
        fact(
            f"{p}.churned",
            f"{{n}} churned {sp(label)}customers account for {{peak}} of peak ARR.",
            """MATCH (c:Customer {status:'churned'}) WHERE c.segment IN $segs
            RETURN count(c) AS n, round(sum(c.peak_arr), 2) AS peak""",
            a,
        ),
        fact(
            f"{p}.paid",
            f"{{n}} paid invoices issued in 2026 to {sp(label)}customers total {{amount}}.",
            """MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'paid'})
            WHERE c.segment IN $segs AND i.issued_on >= date('2026-01-01') AND i.issued_on < date('2027-01-01')
            RETURN count(i) AS n, round(sum(i.amount), 2) AS amount""",
            a,
        ),
    ]


# ------------------------------------------------------------------------ I05 on-call

_INC = """MATCH (s:Service) WHERE s.tier IN $tiers
OPTIONAL MATCH (s)<-[:AFFECTS]-(i:Incident)
WITH s, count(DISTINCT i) AS ni
OPTIONAL MATCH (e:Employee)-[:ON_CALL_FOR]->(s)
WITH s, ni, count(DISTINCT e) AS oc"""


def oncall_facts(p: str, tiers: list[int], label: str, min_inc: int) -> list[dict]:
    a = {"tiers": tiers}
    return [
        fact(
            f"{p}.top",
            f"Among {label} the one affected by the most incidents is {{name}} ({{n}} incidents).",
            _INC + " RETURN s.name AS name, ni AS n ORDER BY ni DESC, name LIMIT 1",
            a,
        ),
        fact(
            f"{p}.toponcall",
            "The on-call engineers for that service are {v}.",
            _INC
            + """ WITH s, ni ORDER BY ni DESC, s.name LIMIT 1
            MATCH (e:Employee)-[:ON_CALL_FOR]->(s) RETURN DISTINCT e.name AS name ORDER BY name""",
            a,
        ),
        fact(
            f"{p}.engineer",
            f"Among {label}, the engineer on call for services affected by the most distinct incidents is {{name}} "
            "({services} services, {incidents} incidents).",
            """MATCH (e:Employee)-[:ON_CALL_FOR]->(s:Service)<-[:AFFECTS]-(i:Incident) WHERE s.tier IN $tiers
            RETURN e.name AS name, count(DISTINCT s) AS services, count(DISTINCT i) AS incidents
            ORDER BY incidents DESC, name LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.single",
            f"{{v}} of {label} have exactly one on-call engineer.",
            _INC + " WHERE oc = 1 RETURN count(s) AS n",
            a,
        ),
        fact(
            f"{p}.busy",
            f"Among {label}, those with at least {min_inc} incidents, with incident count and number of on-call engineers (service / incidents / engineers): {{v}}.",
            _INC + " WHERE ni >= $min RETURN s.name AS name, ni, oc ORDER BY name",
            {**a, "min": min_inc},
        ),
    ]


# ---------------------------------------------------------------------- I06 overdue

_OVD = """MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(s:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'})
WHERE c.segment IN $segs"""


def overdue_facts(p: str, segs: list[str], label: str, by_segment: bool) -> list[dict]:
    a = {"segs": segs}
    scope = f"{label} customers" if label else "all customers"
    out = [
        fact(
            f"{p}.total",
            f"{{n}} invoices of {scope} are overdue, {{amount}} in total.",
            _OVD + " RETURN count(i) AS n, round(sum(i.amount), 2) AS amount",
            a,
        )
    ]
    if by_segment:
        out.append(
            fact(
                f"{p}.bysegment",
                "Overdue invoices by segment (segment / invoices / amount): {v}.",
                _OVD
                + " RETURN c.segment AS segment, count(i) AS n, round(sum(i.amount), 2) AS amount ORDER BY segment",
                a,
            )
        )
    out += [
        fact(
            f"{p}.monthly",
            f"{{monthly}} of the {{total}} overdue invoices of {scope} are on monthly billing.",
            _OVD
            + " RETURN sum(CASE WHEN s.billing_cycle = 'monthly' THEN 1 ELSE 0 END) AS monthly, count(i) AS total",
            a,
        ),
        fact(
            f"{p}.cancelled",
            f"{{n}} of the overdue invoices of {scope} ({{amount}}) sit on cancelled subscriptions of churned customers.",
            _OVD
            + """ AND s.status = 'cancelled' AND c.status = 'churned'
            RETURN count(i) AS n, round(sum(i.amount), 2) AS amount""",
            a,
        ),
        fact(
            f"{p}.largest",
            f"The {sp(label)}customer with the largest overdue balance is {{name}} ({{amount}}).",
            _OVD
            + " RETURN c.name AS name, round(sum(i.amount), 2) AS amount ORDER BY amount DESC, name LIMIT 1",
            a,
        ),
    ]
    return out


# -------------------------------------------------------------------- I07 postmortems

_NOPM = "MATCH (i:Incident) WHERE i.postmortem_done = false AND i.severity IN $sevs"


def postmortem_facts(p: str, sevs: list[str], label: str, by_severity: bool) -> list[dict]:
    a = {"sevs": sevs}
    out = [
        fact(
            f"{p}.count",
            f"{{n}} {sp(label)}incidents have no postmortem, {{minutes}} incident minutes in total.",
            _NOPM + " RETURN count(i) AS n, sum(i.duration_minutes) AS minutes",
            a,
        ),
        fact(
            f"{p}.service",
            f"Services affected by at least 3 {sp(label)}incidents without a postmortem (service / incidents): {{v}}.",
            _NOPM
            + """ MATCH (i)-[:AFFECTS]->(s:Service)
            WITH s, count(DISTINCT i) AS n WHERE n >= 3 RETURN s.name AS name, n ORDER BY name""",
            a,
        ),
        fact(
            f"{p}.lead",
            f"The incident lead with the most {sp(label)}incidents without a postmortem is {{name}} ({{n}}).",
            _NOPM
            + """ MATCH (i)-[:LED_BY]->(e:Employee)
            RETURN e.name AS name, count(i) AS n ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
    ]
    if by_severity:
        out.insert(
            1,
            fact(
                f"{p}.severity",
                "Incidents without a postmortem by severity (severity / incidents): {v}.",
                _NOPM + " RETURN i.severity AS severity, count(i) AS n ORDER BY severity",
                a,
            ),
        )
    return out


# ------------------------------------------------------------------------- I08 deploys

_CAUSED = """MATCH (i:Incident)-[:CAUSED_BY]->(d:Deployment) WHERE i.severity IN $sevs"""


def deploy_facts(p: str, sevs: list[str], label: str) -> list[dict]:
    a = {"sevs": sevs}
    return [
        fact(
            f"{p}.caused",
            f"{{caused}} of the {{total}} {sp(label)}incidents trace back to a deployment.",
            """MATCH (i:Incident) WHERE i.severity IN $sevs
            RETURN count(i) AS total,
            sum(CASE WHEN EXISTS { MATCH (i)-[:CAUSED_BY]->(:Deployment) } THEN 1 ELSE 0 END) AS caused""",
            a,
        ),
        fact(
            f"{p}.status",
            f"{sp(label).capitalize()}incidents by status of the deployment that caused them (status / incidents): {{v}}.",
            _CAUSED + " RETURN d.status AS status, count(i) AS n ORDER BY status",
            a,
        ),
        fact(
            f"{p}.service",
            f"The service whose deployments caused the most {sp(label)}incidents is {{name}} ({{n}}).",
            _CAUSED
            + """ MATCH (d)-[:OF_SERVICE]->(s:Service)
            RETURN s.name AS name, count(DISTINCT i) AS n ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.deployer",
            f"The engineer who deployed the changes behind the most {sp(label)}incidents is {{name}} ({{n}}).",
            _CAUSED
            + """ MATCH (d)-[:DEPLOYED_BY]->(e:Employee)
            RETURN e.name AS name, count(DISTINCT i) AS n ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
    ]


# -------------------------------------------------------------------- I09 product load

_TP = """MATCH (c:Customer)-[:OPENED]->(t:Ticket)-[:ABOUT_PRODUCT]->(p:Product) WHERE c.segment IN $segs"""


def product_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"segs": segs}
    label = f"{label} customers" if label else "all customers"
    return [
        fact(
            f"{p}.counts",
            f"Tickets by product from {label} (product / tickets): {{v}}.",
            _TP + " RETURN p.name AS product, count(t) AS n ORDER BY product",
            a,
        ),
        fact(
            f"{p}.top",
            f"The product with the most tickets from {label} is {{product}} ({{n}}).",
            _TP + " RETURN p.name AS product, count(t) AS n ORDER BY n DESC, product LIMIT 1",
            a,
        ),
        fact(
            f"{p}.slow",
            f"The product with the longest mean resolution time among resolved tickets from {label} is "
            "{product} ({minutes} minutes).",
            _TP
            + """ AND t.resolution_minutes IS NOT NULL
            RETURN p.name AS product, round(avg(t.resolution_minutes), 1) AS minutes
            ORDER BY minutes DESC, product LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.csat",
            f"The product with the lowest mean CSAT among {label} is {{product}} ({{csat}}).",
            _TP
            + """ AND t.csat IS NOT NULL
            RETURN p.name AS product, round(avg(t.csat), 2) AS csat ORDER BY csat, product LIMIT 1""",
            a,
        ),
    ]


# ------------------------------------------------------------------ I10 contraction

_CONTRACT = (
    """MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs AND c.arr < c.peak_arr"""
)


def contraction_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"segs": segs}
    return [
        fact(
            f"{p}.names",
            f"The active {sp(label)}customers whose ARR is below their peak are {{v}}.",
            _CONTRACT + " RETURN c.name AS name ORDER BY name",
            a,
        ),
        fact(
            f"{p}.lost",
            "Those customers have lost {v} of ARR since their peaks.",
            _CONTRACT + " RETURN round(sum(c.peak_arr - c.arr), 2) AS lost",
            a,
        ),
        fact(
            f"{p}.largest",
            "The largest drop is {name}: from {peak} to {arr}.",
            _CONTRACT
            + """ RETURN c.name AS name, c.peak_arr AS peak, c.arr AS arr
            ORDER BY c.peak_arr - c.arr DESC, name LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.top5",
            f"The five largest active {sp(label)}customers by ARR hold {{top5}} of {{total}} ({{share}} percent).",
            """MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs
            WITH c ORDER BY c.arr DESC, c.name
            WITH collect(c.arr) AS arrs
            WITH reduce(s = 0.0, x IN arrs[0..5] | s + x) AS top5, reduce(s = 0.0, x IN arrs | s + x) AS total
            RETURN round(top5, 2) AS top5, round(total, 2) AS total, round(100.0 * top5 / total, 1) AS share""",
            a,
        ),
    ]


# -------------------------------------------------------------------- I11 renewals

_REN = """MATCH (c:Customer {status:'active'})-[:HAS_SUBSCRIPTION]->(s:Subscription {status:'active'})
WHERE s.auto_renew = false AND s.renewal_date >= date($start) AND s.renewal_date < date($end)"""


def renewal_facts(p: str, start: str, end: str, label: str) -> list[dict]:
    a = {"start": start, "end": end}
    return [
        fact(
            f"{p}.count",
            f"{{v}} active subscriptions renewing in {label} do not auto-renew.",
            _REN + " RETURN count(s) AS n",
            a,
        ),
        fact(
            f"{p}.customers",
            "The customers that own them are {v}.",
            _REN + " RETURN DISTINCT c.name AS name ORDER BY name",
            a,
        ),
        fact(
            f"{p}.arr",
            "Their annualised value (12 times MRR) is {v}.",
            _REN + " RETURN round(12 * sum(s.mrr), 2) AS v",
            a,
        ),
        fact(
            f"{p}.largest",
            "The largest of them by annualised value is held by {name} ({arr}).",
            _REN
            + " RETURN c.name AS name, round(12 * s.mrr, 2) AS arr ORDER BY s.mrr DESC, name LIMIT 1",
            a,
        ),
        fact(
            f"{p}.first",
            "The earliest renewal date among them is {v}.",
            _REN + " RETURN toString(min(s.renewal_date)) AS v",
            a,
        ),
    ]


# -------------------------------------------------------------------- I12 churned

_CH = "MATCH (c:Customer {status:'churned'}) WHERE c.segment IN $segs"


def churn_signal_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"segs": segs}
    return [
        fact(
            f"{p}.names",
            f"The churned {sp(label)}customers with their churn dates are {{v}}.",
            _CH + " RETURN c.name AS name, toString(c.churned_on) AS churned_on ORDER BY name",
            a,
        ),
        fact(
            f"{p}.overdue",
            f"The churned {sp(label)}customers with an overdue invoice: {{customers}} customers, {{n}} invoices, {{amount}} in total.",
            _CH
            + """ MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'})
            RETURN count(DISTINCT c) AS customers, count(i) AS n, round(sum(i.amount), 2) AS amount""",
            a,
        ),
        fact(
            f"{p}.peak",
            f"The churned {sp(label)}customers had {{v}} of peak ARR.",
            _CH + " RETURN round(sum(c.peak_arr), 2) AS v",
            a,
        ),
        fact(
            f"{p}.recent",
            f"Churned {sp(label)}customers that opened tickets in the 90 days before churning (customer / tickets): {{v}}.",
            _CH
            + """ MATCH (c)-[:OPENED]->(t:Ticket)
            WHERE t.opened_at >= localdatetime(toString(c.churned_on - duration('P90D')) + 'T00:00:00')
            AND t.opened_at < localdatetime(toString(c.churned_on) + 'T00:00:00')
            RETURN c.name AS name, count(t) AS n ORDER BY name""",
            a,
        ),
        fact(
            f"{p}.csat",
            f"The lowest CSAT score any churned {sp(label)}customer gave is {{score}}, by {{name}}.",
            _CH
            + """ MATCH (c)-[:OPENED]->(t:Ticket) WHERE t.csat IS NOT NULL
            RETURN t.csat AS score, c.name AS name ORDER BY score, name LIMIT 1""",
            a,
        ),
    ]


# --------------------------------------------------------------- I13 account managers

_AM = """MATCH (c:Customer {status:'active'}) WHERE c.segment IN $segs"""


def am_facts(p: str, segs: list[str], label: str) -> list[dict]:
    a = {"segs": segs}
    return [
        fact(
            f"{p}.top",
            f"The account manager with the most {sp(label)}ARR is {{name}}: {{arr}} across {{n}} customers.",
            _AM
            + """ MATCH (c)-[:ACCOUNT_MANAGER]->(e:Employee)
            RETURN e.name AS name, round(sum(c.arr), 2) AS arr, count(c) AS n ORDER BY sum(c.arr) DESC, name LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.none",
            f"{{n}} active {sp(label)}customers have no account manager, holding {{arr}} of ARR.",
            _AM
            + """ AND NOT EXISTS { MATCH (c)-[:ACCOUNT_MANAGER]->(:Employee) }
            RETURN count(c) AS n, round(sum(c.arr), 2) AS arr""",
            a,
        ),
        fact(
            f"{p}.managed",
            f"{{v}} of {sp(label)}ARR is managed by a named account manager.",
            _AM
            + """ AND EXISTS { MATCH (c)-[:ACCOUNT_MANAGER]->(:Employee) }
            RETURN round(sum(c.arr), 2) AS v""",
            a,
        ),
        fact(
            f"{p}.most",
            f"The account manager with the most {sp(label)}customers is {{name}} ({{n}}).",
            _AM
            + """ MATCH (c)-[:ACCOUNT_MANAGER]->(e:Employee)
            RETURN e.name AS name, count(c) AS n ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
    ]


# ----------------------------------------------------------------- I14 support response

_SUP = """MATCH (t:Ticket)-[:ABOUT_PRODUCT]->(p:Product) WHERE p.name IN $products AND t.resolution_minutes IS NOT NULL"""


def response_facts(p: str, products: list[str], label: str) -> list[dict]:
    a = {"products": products}
    return [
        fact(
            f"{p}.priority",
            f"Mean resolution minutes by priority for {label} (priority / minutes): {{v}}.",
            _SUP
            + " RETURN t.priority AS priority, round(avg(t.resolution_minutes), 1) AS minutes ORDER BY priority",
            a,
        ),
        fact(
            f"{p}.slowest",
            f"The priority with the longest mean resolution for {label} is {{priority}} ({{minutes}} minutes).",
            _SUP
            + " RETURN t.priority AS priority, round(avg(t.resolution_minutes), 1) AS minutes ORDER BY minutes DESC LIMIT 1",
            a,
        ),
        fact(
            f"{p}.urgent",
            f"Urgent tickets for {label} get a first response after {{v}} minutes on average.",
            _SUP + " AND t.priority = 'urgent' RETURN round(avg(t.first_response_minutes), 1) AS v",
            a,
        ),
        fact(
            f"{p}.agent",
            f"The agent who handled the most resolved tickets for {label} is {{name}} ({{n}} tickets, mean resolution {{minutes}} minutes).",
            _SUP
            + """ MATCH (t)-[:HANDLED_BY]->(e:Employee)
            RETURN e.name AS name, count(t) AS n, round(avg(t.resolution_minutes), 1) AS minutes
            ORDER BY n DESC, name LIMIT 1""",
            a,
        ),
        fact(
            f"{p}.channel",
            f"The channel with the longest mean first response for {label} is {{channel}} ({{minutes}} minutes).",
            _SUP
            + " RETURN t.channel AS channel, round(avg(t.first_response_minutes), 1) AS minutes ORDER BY minutes DESC LIMIT 1",
            a,
        ),
    ]


# ------------------------------------------------------------------------- task table


def pick(facts: list[dict], *suffixes: str) -> list[dict]:
    return [f for f in facts if f["id"].rsplit(".", 1)[1] in suffixes]


def definitions() -> list[dict]:
    """Each definition: the parent task and its three follow-ons (question text and facts)."""
    d: list[dict] = []

    # I01 churn risk
    base = churn_facts("I01", SEGS)
    d.append(
        {
            "id": "I01",
            "title": "Active customers at churn risk",
            "question": (
                "Which active customers are at risk of churning? Treat an active customer as at "
                "risk when it has at least one overdue invoice and at least one ticket that is "
                "still open, pending or escalated. For each one give the overdue amount, the "
                "number of unresolved tickets and the ARR, and state how much ARR is at risk in total."
            ),
            "facts": base,
            "reworded": (
                "Our CS lead wants a list of accounts that are still active but behind on an "
                "invoice while a support ticket is unresolved (open, pending or escalated). "
                "Who are they, what does each owe, how many tickets are unresolved for each, and "
                "what is the combined ARR?"
            ),
            "adjacent": (
                "Among the active customers that have both an overdue invoice and an unresolved "
                "(open, pending or escalated) ticket, which one has the largest ARR, and how much "
                "overdue money do they owe in total?",
                pick(base, "names")
                + [
                    fact(
                        "I01a.largest",
                        "The at-risk customer with the largest ARR is {name} ({arr}).",
                        _RISK
                        + " RETURN c.name AS name, c.arr AS arr ORDER BY c.arr DESC, name LIMIT 1",
                        {"segs": SEGS},
                    ),
                    fact(
                        "I01a.owed",
                        "The at-risk customers owe {v} in overdue invoices in total.",
                        _RISK
                        + """ MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'})
                        RETURN round(sum(i.amount), 2) AS v""",
                        {"segs": SEGS},
                    ),
                ],
            ),
            "changed": (
                "Same churn-risk review (active customer with an overdue invoice and an "
                "unresolved ticket), but only for SMB customers: who is at risk, what do they "
                "owe, how many tickets are unresolved and what ARR is at risk?",
                churn_facts("I01c", ["SMB"]),
                "customer segment: SMB only",
            ),
        }
    )

    # I02 ticket spike
    base = spike_facts("I02", "2026-10", OCT, "October 2026", "September 2026") + [
        spike_cause_fact("I02", OCT, "October 2026")
    ]
    d.append(
        {
            "id": "I02",
            "title": "What caused the October 2026 ticket spike",
            "question": (
                "Ticket volume jumped in October 2026. How many tickets were opened that month "
                "compared with September 2026, which incident drove the most of them, what "
                "caused that incident, and which product were tickets about most?"
            ),
            "facts": base,
            "reworded": (
                "Support saw a surge of new tickets in October 2026. Work out how big it was "
                "against the month before, whether an incident explains it, what led to that "
                "incident, and which product the tickets concentrated on."
            ),
            "adjacent": (
                "Which customers opened at least 3 tickets in October 2026, and which product did "
                "the October tickets concentrate on?",
                pick(base, "product")
                + [
                    fact(
                        "I02a.customers",
                        "The customers that opened at least 3 tickets in October 2026 are {v}.",
                        f"""MATCH (c:Customer)-[:OPENED]->(t:Ticket) WHERE {_MONTH}
                        WITH c, count(t) AS n WHERE n >= 3 RETURN c.name AS name ORDER BY name""",
                        OCT,
                    ),
                    fact(
                        "I02a.urgent",
                        "{v} of the tickets opened in October 2026 had urgent priority.",
                        f"MATCH (t:Ticket) WHERE {_MONTH} AND t.priority = 'urgent' RETURN count(t) AS v",
                        OCT,
                    ),
                ],
            ),
            "changed": (
                "Same question for April 2026: how many tickets were opened compared with "
                "March 2026, which incident drove the most of them, what caused it, and which "
                "product were tickets about most?",
                spike_facts("I02c", "2026-04", APR, "April 2026", "March 2026")
                + [spike_cause_fact("I02c", APR, "April 2026")],
                "month: April 2026 instead of October 2026",
            ),
        }
    )

    # I03 single points of failure
    base = spof_facts("I03", SEGS, "enterprise-plan")
    d.append(
        {
            "id": "I03",
            "title": "Single points of failure behind enterprise-plan customers",
            "question": (
                "Which services are single points of failure for our enterprise-plan customers? "
                "Work from the products each active enterprise-plan customer has an active "
                "subscription to, to the services that implement those products' features, and "
                "treat a service as a single point of failure when exactly one engineer is on "
                "call for it. List them, say which ones sit behind every enterprise customer's "
                "products, and say which has had the most incidents."
            ),
            "facts": base,
            "reworded": (
                "Which services would we struggle to cover if one person were unavailable and "
                "that our enterprise-plan customers depend on? Use active subscriptions to find "
                "products, product features to find services, and count on-call engineers per "
                "service; one engineer means a single point of failure."
            ),
            "adjacent": (
                "Of the services with exactly one on-call engineer behind the enterprise-plan "
                "customers' products, which has been affected by the most incidents, and who is "
                "the engineer on call for it?",
                pick(base, "single", "incidents")
                + [
                    fact(
                        "I03a.who",
                        "The only on-call engineer for that service is {v}.",
                        _BEHIND
                        + """ WHERE oc = 1 OPTIONAL MATCH (s)<-[:AFFECTS]-(i:Incident)
                        WITH s, count(i) AS n ORDER BY n DESC, s.name LIMIT 1
                        MATCH (e:Employee)-[:ON_CALL_FOR]->(s) RETURN DISTINCT e.name AS v""",
                        {"tier": "enterprise", "segs": SEGS},
                    )
                ],
            ),
            "changed": (
                "Same single-point-of-failure review, but only for enterprise-plan customers in "
                "the SMB segment: who they are, how many services sit behind their products, "
                "which of those have exactly one on-call engineer, which sit behind every one "
                "of those customers' products, and which has had the most incidents?",
                spof_facts("I03c", ["SMB"], "enterprise-plan SMB"),
                "customer segment: SMB only (enterprise-plan customers)",
            ),
        }
    )

    # I04 revenue definitions
    base = revenue_facts("I04", SEGS, "")
    d.append(
        {
            "id": "I04",
            "title": "Reconcile ARR with peak ARR and invoiced revenue",
            "question": (
                "Finance quotes revenue from paid invoices and sales quotes ARR, and the two do "
                "not look alike. For all segments: what do the ARR column on active customers and "
                "twelve times the MRR of active subscriptions each give, how far is peak ARR above "
                "current ARR and how much of that is contraction on active customers versus churned "
                "customers, and how many paid invoices issued in 2026 are there and what do they total?"
            ),
            "facts": base,
            "reworded": (
                "Two revenue numbers are in circulation: ARR from the customer records and cash "
                "from paid invoices. Reconcile them for all segments: ARR by customer column and "
                "by 12 x subscription MRR, the gap to peak ARR split into shrinking active "
                "accounts and churned accounts, and the count and total of 2026 paid invoices."
            ),
            "adjacent": (
                "How is the ARR of active customers split across segments, and does it still "
                "agree with twelve times the MRR of active subscriptions?",
                pick(base, "arr", "mrr12")
                + [
                    fact(
                        "I04a.segments",
                        "ARR of active customers by segment (segment / ARR): {v}.",
                        """MATCH (c:Customer {status:'active'})
                        RETURN c.segment AS segment, round(sum(c.arr), 2) AS arr ORDER BY segment""",
                        {},
                    )
                ],
            ),
            "changed": (
                "Same revenue reconciliation, but only for SMB customers: ARR and twelve times "
                "subscription MRR, the gap to peak ARR split into contraction and churn, and the "
                "count and total of paid invoices issued in 2026.",
                revenue_facts("I04c", ["SMB"], "SMB"),
                "customer segment: SMB only",
            ),
        }
    )

    # I05 on-call load vs incidents
    base = oncall_facts("I05", [0, 1, 2, 3], "all services", 5)
    d.append(
        {
            "id": "I05",
            "title": "On-call load against incident load",
            "question": (
                "Is on-call coverage matched to incident load? An incident counts against every "
                "service it affects. Which service has been affected by the most incidents and "
                "who is on call for it; which engineer is on call for services affected by the "
                "most distinct incidents; how many services have only one on-call engineer; and "
                "which services with at least 5 incidents have how many engineers on call?"
            ),
            "facts": base,
            "reworded": (
                "Compare incident load with on-call staffing per service (an incident counts for "
                "each service it affects): the most-hit service and its rota, the engineer whose "
                "services see the most distinct incidents, the number of one-person rotas, and "
                "the services with 5 or more incidents together with their rota sizes."
            ),
            "adjacent": (
                "Which service has been affected by the most incidents, who is on call for it, "
                "and how many services have never been affected by an incident?",
                pick(base, "top", "toponcall")
                + [
                    fact(
                        "I05a.quiet",
                        "The number of services never affected by an incident is {v}.",
                        """MATCH (s:Service) WHERE NOT EXISTS { MATCH (s)<-[:AFFECTS]-(:Incident) }
                        RETURN count(s) AS v""",
                        {},
                    )
                ],
            ),
            "changed": (
                "Same on-call versus incident review, limited to tier 1 services: the most-hit "
                "tier 1 service and its rota, the engineer whose tier 1 services see the most "
                "distinct incidents, how many tier 1 services have a single on-call engineer, "
                "and the tier 1 services with at least 3 incidents with their rota sizes.",
                oncall_facts("I05c", [1], "tier 1 services", 3),
                "service tier: tier 1 only",
            ),
        }
    )

    # I06 overdue invoices
    base = overdue_facts("I06", SEGS, "", True)
    d.append(
        {
            "id": "I06",
            "title": "Overdue invoices by segment and what they share",
            "question": (
                "How many invoices are overdue and for how much, how does that split by customer "
                "segment, and what do the overdue invoices have in common (billing cycle, "
                "subscription and customer status)? Which customer has the largest overdue balance?"
            ),
            "facts": base,
            "reworded": (
                "Give me the overdue receivables picture: invoice count and amount, the breakdown "
                "per segment, any pattern across billing cycle and whether the subscription was "
                "cancelled and the customer churned, and the single biggest overdue balance by customer."
            ),
            "adjacent": (
                "How many overdue invoices are there in total, and how many of them are on "
                "subscriptions of each plan tier?",
                pick(base, "total")
                + [
                    fact(
                        "I06a.tiers",
                        "Overdue invoices by subscription plan tier (plan / invoices): {v}.",
                        """MATCH (:Customer)-[:HAS_SUBSCRIPTION]->(s:Subscription)-[:HAS_INVOICE]->(i:Invoice {status:'overdue'})
                        RETURN s.plan_tier AS plan, count(i) AS n ORDER BY plan""",
                        {},
                    )
                ],
            ),
            "changed": (
                "Same overdue-invoice review for Startup customers only: how many invoices and "
                "how much, the share on monthly billing, how many sit on cancelled subscriptions "
                "of churned customers, and the largest overdue balance.",
                overdue_facts("I06c", ["Startup"], "Startup", False),
                "customer segment: Startup only",
            ),
        }
    )

    # I07 postmortems
    base = postmortem_facts("I07", SEV, "", True)
    d.append(
        {
            "id": "I07",
            "title": "Incidents without a postmortem",
            "question": (
                "Where are postmortems missing? How many incidents have no postmortem and how many "
                "incident minutes do they add up to, which severities are they, which service is "
                "affected by the most of them, and which incident lead has the most?"
            ),
            "facts": base,
            "reworded": (
                "Audit postmortem coverage: count the incidents with postmortem_done false and sum "
                "their durations, break them down by severity, and name the service and the incident "
                "lead that appear most often among them."
            ),
            "adjacent": (
                "Are there any SEV1 or SEV2 incidents without a postmortem, and how many incidents "
                "without a postmortem are there in total?",
                pick(base, "count")
                + [
                    fact(
                        "I07a.high",
                        "{v} SEV1 or SEV2 incidents have no postmortem.",
                        """MATCH (i:Incident) WHERE i.postmortem_done = false AND i.severity IN ['SEV1','SEV2']
                        RETURN count(i) AS v""",
                        {},
                    )
                ],
            ),
            "changed": (
                "Same postmortem audit for SEV3 incidents only: how many lack one and how many "
                "minutes, the service affected by the most of them and the incident lead with the most.",
                postmortem_facts("I07c", ["SEV3"], "SEV3", False),
                "incident severity: SEV3 only",
            ),
        }
    )

    # I08 deployments and incidents
    base = deploy_facts("I08", SEV, "")
    d.append(
        {
            "id": "I08",
            "title": "How many incidents trace back to a deployment",
            "question": (
                "How many incidents were caused by a deployment, out of how many in total? Break "
                "the deployment-caused ones down by the deployment's status, and say which service "
                "and which engineer are behind the most of them."
            ),
            "facts": base,
            "reworded": (
                "What share of our incidents have a causing deployment? Split those by whether the "
                "deployment succeeded, failed or was rolled back, and find the service and the "
                "deploying engineer that show up most."
            ),
            "adjacent": (
                "Which engineer deployed the changes behind the most incidents, and how many "
                "incidents had a causing deployment?",
                pick(base, "caused", "deployer"),
            ),
            "changed": (
                "Same deployment-cause review for SEV1 and SEV2 incidents only: how many of them "
                "trace back to a deployment, the split by deployment status, and the service and "
                "engineer behind the most.",
                deploy_facts("I08c", ["SEV1", "SEV2"], "SEV1 and SEV2"),
                "incident severity: SEV1 and SEV2 only",
            ),
        }
    )

    # I09 product support load
    base = product_facts("I09", SEGS, "")
    d.append(
        {
            "id": "I09",
            "title": "Support load and quality per product",
            "question": (
                "Where does the support load sit? Give the number of tickets per product, the "
                "product with the most tickets, the product whose resolved tickets took longest "
                "on average to resolve, and the product with the lowest mean CSAT."
            ),
            "facts": base,
            "reworded": (
                "Break support down by product: ticket counts, the busiest product, the slowest "
                "product by mean resolution minutes, and the product customers rate lowest on average."
            ),
            "adjacent": (
                "Which product has the most tickets, and which has the longest mean resolution time?",
                pick(base, "top", "slow"),
            ),
            "changed": (
                "Same product support review using only tickets opened by Mid-Market customers: "
                "tickets per product, the busiest, the slowest to resolve and the lowest mean CSAT.",
                product_facts("I09c", ["Mid-Market"], "Mid-Market"),
                "customer segment: Mid-Market only",
            ),
        }
    )

    # I10 contraction
    base = contraction_facts("I10", SEGS, "")
    d.append(
        {
            "id": "I10",
            "title": "ARR contraction and concentration",
            "question": (
                "Which active customers have shrunk (ARR below peak ARR), how much ARR have they "
                "lost in total, which one lost the most, and how concentrated is ARR: what do the "
                "five largest active customers hold out of the total?"
            ),
            "facts": base,
            "reworded": (
                "Find accounts that are still active but paying less than at their peak, total "
                "the ARR lost, name the biggest drop with its peak and current ARR, and report "
                "what share of active ARR the top five customers hold."
            ),
            "adjacent": (
                "Which active customer has lost the most ARR since its peak, and what is the "
                "total ARR lost by shrinking active customers?",
                pick(base, "largest", "lost"),
            ),
            "changed": (
                "Same contraction and concentration review for SMB customers only: which active "
                "SMB customers have shrunk, how much ARR they lost, the biggest drop, and the "
                "share of active SMB ARR held by the five largest.",
                contraction_facts("I10c", ["SMB"], "SMB"),
                "customer segment: SMB only",
            ),
        }
    )

    # I11 renewals
    base = renewal_facts("I11", "2026-12-01", "2027-03-01", "December 2026 to February 2027")
    d.append(
        {
            "id": "I11",
            "title": "Renewals without auto-renew",
            "question": (
                "Which active subscriptions renew between 2026-12-01 and 2027-02-28 and are not "
                "set to auto-renew? How many are there, which customers own them, what is their "
                "annualised value (12 times MRR), which is the largest and when is the earliest renewal?"
            ),
            "facts": base,
            "reworded": (
                "List renewals coming up from 1 December 2026 to the end of February 2027 where "
                "auto_renew is false on an active subscription: the count, the customers, the "
                "annualised value (12 x MRR), the biggest one and the first renewal date."
            ),
            "adjacent": (
                "Which customers have active subscriptions without auto-renew renewing between "
                "2026-12-01 and 2027-02-28, and what is the combined annualised value?",
                pick(base, "customers", "arr"),
            ),
            "changed": (
                "Same renewal review for the window 2027-09-01 to 2027-11-30: active subscriptions "
                "without auto-renew, the customers, annualised value, the largest and the earliest date.",
                renewal_facts("I11c", "2027-09-01", "2027-12-01", "September to November 2027"),
                "window: September to November 2027",
            ),
        }
    )

    # I12 churned customers
    base = churn_signal_facts("I12", SEGS, "")
    d.append(
        {
            "id": "I12",
            "title": "What churned customers had in common",
            "question": (
                "Look at the customers that have churned. Who are they and when did they churn, "
                "did they have overdue invoices (how many, how much), how much peak ARR did we lose, "
                "which of them opened tickets in the 90 days before churning, and what is the lowest "
                "CSAT score any of them gave?"
            ),
            "facts": base,
            "reworded": (
                "Post-mortem the lost accounts: names and churn dates, whether overdue invoices "
                "were outstanding (count and amount), peak ARR lost, tickets raised in the 90 days "
                "before the churn date, and the worst CSAT rating among them."
            ),
            "adjacent": (
                "Did every churned customer have an overdue invoice, and how much peak ARR did "
                "the churned customers represent?",
                pick(base, "overdue", "peak"),
            ),
            "changed": (
                "Same churn post-mortem for SMB customers only: who churned and when, overdue "
                "invoices, peak ARR lost, tickets in the 90 days before churn, lowest CSAT score.",
                churn_signal_facts("I12c", ["SMB"], "SMB"),
                "customer segment: SMB only",
            ),
        }
    )

    # I13 account managers
    base = am_facts("I13", SEGS, "")
    d.append(
        {
            "id": "I13",
            "title": "Account manager coverage and concentration",
            "question": (
                "How is ARR spread over account managers? Which account manager carries the most "
                "ARR (and how many customers), which has the most customers, how many active "
                "customers have no account manager and what ARR do they hold, and how much ARR is "
                "managed by a named account manager?"
            ),
            "facts": base,
            "reworded": (
                "Review customer-success coverage: the account manager with the biggest book by "
                "ARR, the one with the most accounts, the active customers that have no account "
                "manager at all (count and ARR), and the total ARR that has one."
            ),
            "adjacent": (
                "Which account manager carries the most ARR, and how many active customers have "
                "no account manager?",
                pick(base, "top", "none"),
            ),
            "changed": (
                "Same account manager review for SMB customers only: the biggest book, the "
                "most accounts, the SMB customers with no account manager and their ARR, "
                "and the managed ARR.",
                am_facts("I13c", ["SMB"], "SMB"),
                "customer segment: SMB only",
            ),
        }
    )

    # I14 support response
    base = response_facts("I14", PRODUCTS, "all products")
    d.append(
        {
            "id": "I14",
            "title": "Support response and resolution times",
            "question": (
                "How fast does support respond and resolve? Use resolved tickets (those with a "
                "resolution time). Give mean resolution minutes by priority, the slowest priority, "
                "the mean first response for urgent tickets, the agent who handled the most "
                "tickets (with their mean resolution) and the channel with the longest mean first response."
            ),
            "facts": base,
            "reworded": (
                "Summarise support speed on resolved tickets: average minutes to resolve per "
                "priority and which priority is slowest, the urgent-ticket first-response average, "
                "the busiest handler and their average resolution time, and the slowest channel to respond."
            ),
            "adjacent": (
                "Which priority takes longest to resolve on average, and how quickly do urgent "
                "tickets get a first response?",
                pick(base, "slowest", "urgent"),
            ),
            "changed": (
                "Same support speed review using only tickets about Larkspur Vault: mean "
                "resolution by priority, the slowest priority, the urgent first-response average, "
                "the busiest handler and the slowest channel.",
                response_facts("I14c", ["Larkspur Vault"], "Larkspur Vault"),
                "product: Larkspur Vault only",
            ),
        }
    )
    return d


# ------------------------------------------------------------------------------ build


def _rubric(facts: list[dict], values: dict[str, Any]) -> list[dict]:
    out = []
    for f in facts:
        value = values[f["id"]]
        out.append(
            {
                "id": f["id"],
                "fact": render(f["fact_template"], value),
                "fact_template": f["fact_template"],
                "gold_cypher": f["gold_cypher"],
                "gold_params": f["gold_params"],
                "gold_value": value,
            }
        )
    return out


def build_items(run_gold) -> tuple[list[dict], list[dict]]:
    """(parents, follow-ons) with gold values computed by `run_gold(cypher, params) -> rows`."""
    cache: dict[tuple[str, str], Any] = {}

    def value_of(f: dict) -> Any:
        key = (f["gold_cypher"], json.dumps(f["gold_params"], sort_keys=True))
        if key not in cache:
            cache[key] = normalize_rows(run_gold(f["gold_cypher"], f["gold_params"]))
        return cache[key]

    parents, followons = [], []
    for df in definitions():
        tid = df["id"]
        base_values = {f["id"]: value_of(f) for f in df["facts"]}
        parents.append(
            {
                "id": tid,
                "set": "investigation",
                "kind": "investigation",
                "shape_id": tid,
                "title": df["title"],
                "question": df["question"],
                "rubric": _rubric(df["facts"], base_values),
            }
        )
        adj_q, adj_facts = df["adjacent"]
        chg_q, chg_facts, component = df["changed"]
        for suffix, ftype, question, facts, extra in (
            ("reworded", "reworded", df["reworded"], df["facts"], {}),
            ("adjacent", "adjacent", adj_q, adj_facts, {}),
            ("changed", "changed", chg_q, chg_facts, {"changed_component": component}),
        ):
            values = {f["id"]: value_of(f) for f in facts}
            followons.append(
                {
                    "id": f"{tid}-{suffix}",
                    "set": "investigation_followon",
                    "kind": "investigation",
                    "shape_id": tid,
                    "parent": tid,
                    "type": ftype,
                    "title": df["title"],
                    "question": question,
                    "rubric": _rubric(facts, values),
                    **extra,
                }
            )
    return parents, followons


def write_jsonl(path: Path, items: list[dict]) -> None:
    path.write_text("".join(json.dumps(it, default=str) + "\n" for it in items))
