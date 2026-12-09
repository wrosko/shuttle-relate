"""A cryptic twin of the demo company: the same graph (and SQL slice) under terse, legacy-style
names, for measuring how shuttle copes with a schema whose names say little.

    labels          Customer -> CUST_MST, Ticket -> SR, Service -> CMPNT, ...
    relationships   HAS_INVOICE -> REL_07, ACCOUNT_MANAGER -> OWNR, OWNS -> RESP, ...
    properties      per label: Customer.arr -> amt_1, Employee.active -> flg1, Ticket.status
                    -> stat_cd, ... (the same cryptic name means different things on different
                    labels, as in a real legacy schema)
    coded values    Customer.status active/churned/trial -> A/C/T, Ticket.status open ->
                    "10", Incident.severity SEV2 -> "2", ...

The mapping below is the hidden answer key. It is never shown to a model: the product reads
the twin's schema from the store like any other graph. `transform` is deterministic, so the
same seed and scale always give the same twin. No Cypher or SQL is written here: gold queries
are rewritten in `shuttle.graph.demo_cryptic` and `shuttle.targets.demo_cryptic_sql`.
"""

from __future__ import annotations

from typing import Any

from shuttle.demo import builder
from shuttle.errors import ShuttleError

LABELS = {
    "Customer": "CUST_MST",
    "Contact": "CNTCT",
    "Subscription": "SUBSCR",
    "Invoice": "INV_HDR",
    "Product": "PRD",
    "Feature": "PRD_FTR",
    "Ticket": "SR",
    "TicketComment": "SR_NOTE",
    "Service": "CMPNT",
    "Repo": "SCM_REPO",
    "Deployment": "RLS",
    "Incident": "EVT",
    "Team": "ORG_UNIT",
    "Employee": "EMP",
    "Doc": "KB_ART",
}

RELATIONSHIPS = {
    "CONTACT_AT": "CNTCT_CUST",
    "HAS_SUBSCRIPTION": "CUST_SUBSCR",
    "FOR_PRODUCT": "SUBSCR_PRD",
    "HAS_INVOICE": "REL_07",
    "HAS_FEATURE": "PRD_FTR_X",
    "ACCOUNT_MANAGER": "OWNR",
    "OPENED": "REL_03",
    "REPORTED_BY": "RPT_BY",
    "ABOUT_PRODUCT": "SR_PRD",
    "ABOUT_FEATURE": "SR_FTR",
    "HANDLED_BY": "ASGN",
    "HAS_COMMENT": "REL_11",
    "WRITTEN_BY": "AUTH",
    "LINKED_TO_INCIDENT": "REL_17",
    "MEMBER_OF": "EMP_OU",
    "REPORTS_TO": "MGR",
    "OWNS": "RESP",
    "HAS_REPO": "SRC",
    "IMPLEMENTS": "REL_21",
    "DEPENDS_ON": "DEP",
    "ON_CALL_FOR": "ROTA",
    "OF_SERVICE": "TGT",
    "DEPLOYED_BY": "RLS_EMP",
    "AFFECTS": "IMPCT",
    "CAUSED_BY": "REL_25",
    "LED_BY": "IC",
    "RESOLVED_USING": "REF",
    "HAS_POSTMORTEM": "PM",
    "DOCUMENTS": "KB_CMPNT",
    "AUTHORED_BY": "KB_EMP",
}

# owner (original label or relationship type) -> original property -> cryptic property
PROPERTIES: dict[str, dict[str, str]] = {
    "Customer": {
        "id": "cust_id", "name": "cust_nm", "domain": "web_dom", "segment": "cust_seg_cd",
        "region": "rgn_cd", "plan_tier": "tier_cd", "arr": "amt_1", "peak_arr": "amt_2",
        "signed_on": "eff_dt", "status": "stat_cd", "churned_on": "term_dt",
        "industry": "sic_desc", "employee_count": "hc",
    },
    "Contact": {
        "id": "cntct_id", "name": "full_nm", "email": "eml_addr", "title": "job_ttl",
        "is_primary": "flg1",
    },
    "Subscription": {
        "id": "subscr_id", "plan_tier": "tier_cd", "status": "stat_cd", "start_date": "eff_dt",
        "end_date": "term_dt", "renewal_date": "nxt_dt", "seats": "qty", "mrr": "amt_1",
        "billing_cycle": "freq_cd", "auto_renew": "flg2",
    },
    "Invoice": {
        "id": "inv_id", "number": "doc_no", "status": "stat_cd", "amount": "amt_3",
        "currency": "ccy", "issued_on": "doc_dt", "due_on": "due_dt", "paid_on": "clr_dt",
    },
    "Product": {
        "id": "prd_id", "name": "prd_nm", "category": "cat", "launched_on": "ga_dt",
        "list_price_per_seat": "unit_prc",
    },
    "Feature": {
        "id": "ftr_id", "name": "ftr_nm", "description": "dscr", "released_on": "rls_dt",
        "status": "stat_cd", "tags": "tag_lst",
    },
    "Ticket": {
        "id": "sr_id", "subject": "shrt_dscr", "priority": "pri", "status": "stat_cd",
        "channel": "src_cd", "opened_at": "crt_ts", "closed_at": "cls_ts",
        "resolution_minutes": "ttr", "first_response_minutes": "ttfr", "csat": "scr",
        "tags": "tag_lst",
    },
    "TicketComment": {
        "id": "note_id", "body": "txt", "author_type": "typ", "is_internal": "flg1",
        "created_at": "crt_ts",
    },
    "Service": {
        "id": "cmpnt_id", "name": "cmpnt_nm", "tier": "lvl", "language": "lang",
        "lifecycle": "lc_cd", "slo_target": "pct_1", "description": "dscr",
    },
    "Repo": {
        "id": "repo_id", "name": "repo_nm", "language": "lang", "created_on": "crt_dt",
        "archived": "flg3", "loc": "sz",
    },
    "Deployment": {
        "id": "rls_id", "version": "ver", "deployed_at": "exec_ts", "status": "stat_cd",
        "environment": "env", "duration_s": "dur", "commit_count": "chg_cnt",
    },
    "Incident": {
        "id": "evt_id", "title": "shrt_dscr", "severity": "sev", "started_at": "strt_ts",
        "resolved_at": "end_ts", "status": "stat_cd", "duration_minutes": "dur",
        "postmortem_done": "flg2", "summary": "txt",
    },
    "Team": {"id": "ou_id", "name": "ou_nm", "function": "fn_cd", "created_on": "crt_dt"},
    "Employee": {
        "id": "emp_id", "name": "full_nm", "email": "eml_addr", "role": "job_ttl",
        "department": "dept", "hired_on": "eff_dt", "left_on": "term_dt", "active": "flg1",
        "on_call": "flg4", "office": "loc",
    },
    "Doc": {"id": "art_id", "title": "ttl", "kind": "typ", "updated_on": "mod_dt", "url": "uri"},
    "DEPENDS_ON": {"kind": "typ"},
    "ON_CALL_FOR": {"since": "eff_dt"},
}  # fmt: skip

# owner -> original property -> original value -> stored code
CODES: dict[str, dict[str, dict[str, str]]] = {
    "Customer": {
        "status": {"active": "A", "churned": "C", "trial": "T"},
        "segment": {"Enterprise": "10", "Mid-Market": "20", "SMB": "30", "Startup": "40"},
        "plan_tier": {"starter": "1", "team": "2", "business": "3", "enterprise": "4"},
    },
    "Subscription": {
        "status": {"active": "A", "cancelled": "X", "trial": "T"},
        "plan_tier": {"starter": "1", "team": "2", "business": "3", "enterprise": "4"},
        "billing_cycle": {"monthly": "M", "annual": "A"},
    },
    "Invoice": {
        "status": {"paid": "P", "open": "O", "overdue": "D", "void": "V", "refunded": "R"}
    },
    "Feature": {"status": {"ga": "G", "beta": "B", "planned": "P"}},
    "Ticket": {
        "priority": {"urgent": "P1", "high": "P2", "normal": "P3", "low": "P4"},
        "status": {
            "open": "10", "pending": "20", "escalated": "30", "resolved": "40", "closed": "50",
        },
        "channel": {"email": "E", "portal": "W", "chat": "C", "phone": "P"},
    },
    "TicketComment": {"author_type": {"customer": "C", "agent": "A"}},
    "Service": {"lifecycle": {"production": "PRD", "deprecated": "DEP", "experimental": "EXP"}},
    "Deployment": {
        "status": {"succeeded": "S", "failed": "F", "rolled_back": "R"},
        "environment": {"production": "P", "staging": "S"},
    },
    "Incident": {
        "severity": {"SEV1": "1", "SEV2": "2", "SEV3": "3", "SEV4": "4"},
        "status": {"resolved": "R", "monitoring": "M", "open": "O"},
    },
    "Team": {
        "function": {
            "engineering": "ENG", "sre": "SRE", "support": "SUP", "customer-success": "CS",
            "product": "PRD", "executive": "EXE",
        }
    },
    "Doc": {"kind": {"runbook": "RB", "design-doc": "DD", "howto": "HT", "postmortem": "PM"}},
    "DEPENDS_ON": {"kind": {"hard": "H", "soft": "S"}},
}  # fmt: skip

# The SQL slice: table -> (cryptic table, {column -> cryptic column}); column names are mapped
# the same way in every table, so a gold query is rewritten token by token.
SQL_TABLES = {
    "billing_accounts": "BIL_ACCT",
    "payments": "PMT",
    "usage_daily": "USG_DLY",
    "nps_responses": "SRVY_RSP",
}
SQL_COLUMNS = {
    "customer_id": "cust_id",
    "billing_country": "ctry",
    "payment_terms_days": "net_days",
    "credit_limit": "cr_lmt",
    "payment_id": "pmt_id",
    "invoice_id": "inv_id",
    "paid_on": "clr_dt",
    "amount": "amt",
    "method": "mthd_cd",
    "day": "dt",
    "api_calls": "cnt_1",
    "active_seats": "cnt_2",
    "response_id": "rsp_id",
    "responded_on": "rsp_dt",
    "score": "scr",
    "channel": "src_cd",
}
SQL_CODES = {
    "method": {"card": "CC", "ach": "AC", "wire": "WR", "check": "CK"},
    "channel": {"email": "E", "in_app": "A", "call": "C"},
}

CRYPTIC = "cryptic"


def ids() -> dict[str, str]:
    """Cryptic label -> the property that holds its id."""
    return {LABELS[label]: PROPERTIES[label]["id"] for label in LABELS}


def unique_names() -> list[tuple[str, str]]:
    """(cryptic label, cryptic property) pairs that carry the demo's uniqueness constraints."""
    from shuttle.graph.demo_load import UNIQUE_NAMES

    return [(LABELS[label], PROPERTIES[label]["name"]) for label in UNIQUE_NAMES]


def indexes() -> list[tuple[str, str]]:
    from shuttle.graph.demo_load import INDEXES

    return [(LABELS[label], PROPERTIES[label][prop]) for label, prop in INDEXES]


def encode(owner: str, prop: str, value: Any) -> Any:
    """A stored value of the original graph as the twin stores it (lists element by element)."""
    codes = CODES.get(owner, {}).get(prop)
    if codes is None or value is None:
        return value
    if isinstance(value, list | tuple):
        return [codes.get(v, v) for v in value]
    return codes.get(value, value)


def _row(owner: str, row: dict[str, Any]) -> dict[str, Any]:
    names = PROPERTIES.get(owner, {})
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key.startswith("_"):
            continue  # generator bookkeeping, never loaded
        if key not in names:
            raise ShuttleError(f"cryptic mapping has no name for {owner}.{key}")
        out[names[key]] = encode(owner, key, value)
    return out


def transform(g: builder.Graph) -> builder.Graph:
    """The twin of a generated graph: same nodes, relationships and values under the cryptic
    names, coded values in place of words. A label, type or property the mapping does not
    know is an error, so the twin can never silently keep a clear name."""
    out = builder.Graph()
    twin_of: dict[int, dict[str, Any]] = {}
    for label, rows in g.nodes.items():
        if label not in LABELS:
            raise ShuttleError(f"cryptic mapping has no name for label {label}")
        for row in rows:
            twin_of[id(row)] = out.add(LABELS[label], _row(label, row))
    for rel_type, (start, end, rows) in g.rels.items():
        if rel_type not in RELATIONSHIPS:
            raise ShuttleError(f"cryptic mapping has no name for relationship {rel_type}")
        for a, b, props in rows:
            out.rel(RELATIONSHIPS[rel_type], LABELS[start], twin_of[id(a)], LABELS[end],
                    twin_of[id(b)], _row(rel_type, props))  # fmt: skip
    return out


def answer_key() -> dict[str, Any]:
    """The mapping as one JSON-able object, cryptic name first: what a drafted meaning is
    judged against. Evaluation only; nothing in the product reads it."""
    labels = {new: {"original": old} for old, new in LABELS.items()}
    relationships = {new: {"original": old} for old, new in RELATIONSHIPS.items()}
    owners = {**LABELS, **RELATIONSHIPS}
    properties = {}
    for owner, names in PROPERTIES.items():
        for old, new in names.items():
            entry: dict[str, Any] = {"original": f"{owner}.{old}"}
            codes = CODES.get(owner, {}).get(old)
            if codes:
                entry["codes"] = {code: word for word, code in codes.items()}
            properties[f"{owners[owner]}.{new}"] = entry
    return {"labels": labels, "relationships": relationships, "properties": properties}
