"""Pure, deterministic builder for the fictional Larkspur operational graph.

No I/O, no clock, no network. `build(seed, scale)` returns a `Graph` of plain dict rows and
relationships (by reference); `shuttle.graph.demo_load` loads it into Relate. All names, people, customers
and domains are invented; every domain ends in `.example`.

Determinism: every random draw comes from a `random.Random` seeded with a string
(`seed/scale/section`), iteration is always over lists (never sets or dicts keyed by hash order),
and nothing reads the wall clock. "Now" is the fixed date ASOF.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
import random
from dataclasses import dataclass, field

ASOF = dt.date(2026, 12, 1)  # the data is "as of" this day; nothing happens on or after it
WS = dt.date(2024, 12, 1)  # history window for tickets, invoices, deployments, incidents
ASOF_DT = dt.datetime(ASOF.year, ASOF.month, ASOF.day)

# knobs per scale. tpm = baseline tickets per month for a customer of ~$50k ARR.
SCALES = {
    "tiny": dict(
        customers=10,
        eng_teams=3,
        team_size=4,
        agents=4,
        csms=2,
        sres=3,
        services=10,
        deploys=12,
        tpm=0.30,
    ),
    "small": dict(
        customers=74,
        eng_teams=6,
        team_size=6,
        agents=14,
        csms=5,
        sres=5,
        services=22,
        deploys=34,
        tpm=0.30,
    ),
    "medium": dict(
        customers=900,
        eng_teams=12,
        team_size=10,
        agents=60,
        csms=18,
        sres=12,
        services=64,
        deploys=72,
        tpm=0.30,
    ),
    "large": dict(
        customers=5900,
        eng_teams=22,
        team_size=14,
        agents=190,
        csms=55,
        sres=34,
        services=170,
        deploys=125,
        tpm=0.28,
    ),
}

PRODUCTS = [
    ("Larkspur Flow", "automation", dt.date(2018, 3, 12), 18.0, 0.30),
    ("Larkspur Insight", "analytics", dt.date(2019, 6, 4), 25.0, 0.25),
    ("Larkspur Vault", "security", dt.date(2020, 1, 20), 14.0, 0.15),
    ("Larkspur Relay", "messaging", dt.date(2021, 9, 8), 30.0, 0.20),
    ("Larkspur Pulse", "monitoring", dt.date(2022, 5, 17), 22.0, 0.10),
]
FEATURES = {
    "Larkspur Flow": [
        "Workflow Designer",
        "Approval Routing",
        "Scheduled Triggers",
        "Webhook Actions",
        "Template Gallery",
        "Run History",
        "Sandbox Mode",
        "Conditional Branching",
        "Bulk Retry",
        "Audit Trail Export",
        "Flow Role Mapping",
    ],
    "Larkspur Insight": [
        "Dashboard Builder",
        "Scheduled Reports",
        "CSV Export",
        "Anomaly Alerts",
        "Cohort Explorer",
        "Saved Filters",
        "Embedded Charts",
        "Query Cache",
        "Data Connectors",
        "Forecast Widgets",
        "Usage Metering",
    ],
    "Larkspur Vault": [
        "Encrypted Folders",
        "Retention Policies",
        "Legal Hold",
        "Access Reviews",
        "Share Links",
        "Version History",
        "Key Rotation",
        "Malware Scan",
        "Single Sign-On",
        "Audit Log Viewer",
        "Legacy CSV Importer",
    ],
    "Larkspur Relay": [
        "Public REST API",
        "Event Streams",
        "Message Templates",
        "Delivery Receipts",
        "Rate Limit Console",
        "Sandbox Keys",
        "Webhook Replay",
        "Channel Routing",
        "Contact Sync",
        "SMS Fallback",
        "Batch Send",
    ],
    "Larkspur Pulse": [
        "Uptime Checks",
        "Alert Policies",
        "Status Page",
        "Log Search",
        "Synthetic Tests",
        "On Call Schedules",
        "Incident Timeline",
        "Metric Explorer",
        "Service Map",
        "Maintenance Windows",
        "Mobile Push Alerts",
    ],
}
PLANNED = {"Forecast Widgets", "Mobile Push Alerts", "Batch Send", "Legal Hold"}
BETA = {"Anomaly Alerts", "Malware Scan", "SMS Fallback", "Service Map"}
UNIMPLEMENTED_GA = {"Legacy CSV Importer"}  # wrinkle: GA feature whose service was sunset

FIRST_A = [
    "Ta",
    "Mi",
    "Ro",
    "Ka",
    "Sel",
    "Dar",
    "Ha",
    "Lu",
    "Ner",
    "Ori",
    "Be",
    "Fen",
    "Jo",
    "Wil",
    "Yu",
    "Zan",
    "Cal",
    "Eli",
    "Ana",
    "Isa",
    "Pe",
    "Quo",
    "Sun",
    "Vel",
    "Wen",
    "Xa",
    "Bram",
    "Cor",
    "Del",
    "Em",
]
FIRST_B = [
    "vi",
    "ren",
    "lo",
    "ra",
    "nia",
    "dric",
    "mar",
    "lin",
    "sa",
    "ton",
    "des",
    "na",
    "ki",
    "mon",
    "vea",
    "lith",
]
LAST_A = [
    "Orsol",
    "Vance",
    "Brack",
    "Hollin",
    "Quill",
    "Tamsor",
    "Wexl",
    "Drum",
    "Kestr",
    "Pell",
    "Maran",
    "Ostr",
    "Fairl",
    "Gorm",
    "Ilver",
    "Jarr",
    "Lund",
    "Nesk",
    "Pruit",
    "Rowl",
    "Sable",
    "Torv",
    "Ulm",
    "Verd",
    "Wint",
]
LAST_B = ["en", "ford", "wick", "mere", "ley", "ston", "by", "ham", "worth", "dale"]
CO_A = [
    "Brindle",
    "Cobalt",
    "Dunmere",
    "Ember",
    "Fallow",
    "Gantry",
    "Harrow",
    "Ironvale",
    "Juniper",
    "Kelpie",
    "Lantern",
    "Marlow",
    "Nettle",
    "Oxbow",
    "Pinecrest",
    "Quarry",
    "Rookery",
    "Saltmarsh",
    "Thistle",
    "Umber",
    "Vesper",
    "Willow",
    "Yarrow",
    "Zephyr",
]
CO_B = [
    "Logistics",
    "Freight",
    "Health",
    "Labs",
    "Analytics",
    "Foods",
    "Mutual",
    "Robotics",
    "Energy",
    "Media",
    "Works",
    "Systems",
    "Holdings",
    "Bank",
    "Retail",
    "Textiles",
    "Mobility",
    "Pharma",
    "Learning",
    "Studios",
]
CO_C = [
    "",
    "",
    "",
    "North",
    "Pacific",
    "Meridian",
    "Apex",
    "Union",
    "Harbor",
    "Summit",
    "Atlas",
    "Crown",
    "Delta",
    "Prime",
    "Nova",
    "Ridge",
]
INDUSTRIES = [
    "logistics",
    "healthcare",
    "fintech",
    "retail",
    "manufacturing",
    "media",
    "energy",
    "education",
    "telecom",
    "public sector",
    "travel",
]
CITIES = [
    "Port Halvard",
    "Mereton",
    "Koskel",
    "Ashgrove",
    "Tindra",
    "Velmora",
    "Bright Quay",
    "Oldhaven",
]
SVC_NOUN = [
    "ledger",
    "courier",
    "atlas",
    "beacon",
    "cinder",
    "dovetail",
    "ember",
    "fathom",
    "gantry",
    "harbor",
    "inkwell",
    "juno",
    "kiln",
    "lumen",
    "mosaic",
    "nimbus",
    "orchard",
    "parcel",
    "quill",
    "relay",
    "sable",
    "tessel",
    "umbra",
    "vellum",
    "warden",
    "yarn",
    "zephyr",
    "anvil",
    "bramble",
    "cobble",
]
SVC_ROLE = [
    ("store", 0),
    ("auth", 0),
    ("queue", 0),
    ("api", 1),
    ("billing", 1),
    ("indexer", 1),
    ("worker", 2),
    ("scheduler", 2),
    ("exporter", 2),
    ("notifier", 2),
    ("gateway", 3),
    ("portal", 3),
]
ENG_TEAMS = [
    "Platform Core",
    "Identity",
    "Billing Systems",
    "Data Pipeline",
    "Search",
    "Notifications",
    "Mobile",
    "Integrations",
    "Storage",
    "Edge Gateway",
    "Web App",
    "Workflow Engine",
    "Analytics Engine",
    "Monitoring Core",
    "Developer Tools",
    "Messaging",
    "Reporting",
    "Security Engineering",
    "Compliance",
    "Admin Console",
    "Billing Ops",
    "Data Platform",
]
LANGS = ["Go", "Python", "Java", "TypeScript", "Rust", "Kotlin"]
TIER_MULT = {"starter": 1.0, "team": 1.6, "business": 2.4, "enterprise": 3.5}
MONTH_W = [0.9, 0.9, 1.15, 1.0, 1.0, 1.1, 0.85, 0.8, 1.15, 1.05, 1.2, 0.9]
DOW_W = [1.3, 1.2, 1.1, 1.0, 0.85, 0.25, 0.2]
HOURS = list(range(7, 20))
HOUR_W = [3, 8, 12, 14, 12, 7, 10, 12, 10, 8, 4, 2, 1]

SUBJECTS = [
    ("{f} is not working after the latest update", "bug"),
    ("How do I configure {f} for several workspaces?", "how-to"),
    ("Unexpected error when using {f}", "bug"),
    ("{f} is slow for our largest account", "performance"),
    ("Feature request: finer permissions for {f}", "feature-request"),
    ("{f} results differ from last week", "data-quality"),
    ("Invoice question related to {f}", "billing"),
    ("Cannot access {f} since the SSO change", "access"),
    ("{f} times out intermittently", "performance"),
    ("Need documentation for {f} limits", "how-to"),
]
INCIDENT_SUBJECTS = [
    "{f} unavailable, errors since this morning",
    "Outage affecting {f}",
    "{f} returns errors for every request",
    "Degraded performance on {f}",
]
DETAILS = [
    "We first noticed it yesterday afternoon.",
    "It affects everyone on our team, not only me.",
    "A screenshot is attached to the portal entry.",
    "This blocks our month-end process.",
    "Nothing changed on our side as far as we can tell.",
    "It worked fine until the weekend.",
    "We are on the annual plan and expected this to be included.",
    "Happy to jump on a call if that helps.",
]
REPLIES = [
    "Thanks for the report, I can reproduce this and I am looking into it.",
    "Could you share the workspace id and a rough timestamp?",
    "I have raised this with the owning engineering team and will update you here.",
    "A fix is scheduled for the next release.",
    "This should be resolved now; please try again and let me know.",
    "That behaviour is documented in the limits page, but I agree it is confusing.",
    "I have increased the limit on your account as a stop-gap.",
    "Closing this as resolved; reply to reopen.",
]
INTERNAL = [
    "Escalated to the owning team; suspect the last deployment.",
    "Reproduced in staging, logs attached to the thread.",
    "Not a defect: configuration issue on the customer side.",
    "Waiting on the owning team for a config change.",
]


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)  # label -> [row dicts]
    rels: dict = field(
        default_factory=dict
    )  # type -> (src_label, dst_label, [(a_row, b_row, props)])
    notes: dict = field(
        default_factory=dict
    )  # facts about deliberate wrinkles, for the README/tests

    def add(self, label, row):
        self.nodes.setdefault(label, []).append(row)
        return row

    def rel(self, typ, sl, a, dl, b, props=None):
        self.rels.setdefault(typ, (sl, dl, []))[2].append((a, b, props or {}))

    def counts(self):
        return {k: len(v) for k, v in sorted(self.nodes.items())}, {
            k: len(v[2]) for k, v in sorted(self.rels.items())
        }


def _rng(seed, scale, name):
    return random.Random(f"{seed}/{scale}/{name}")


def poisson(rng, lam):
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def add_months(d, n):
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, min(d.day, 28))


def dt_at(day, rng, hours=HOURS, weights=HOUR_W):
    h = rng.choices(hours, weights)[0]
    return dt.datetime(day.year, day.month, day.day, h, rng.randrange(60), rng.randrange(60))


class DayPicker:
    """Samples a day in [lo, hi] with weekday and month seasonality and slow growth."""

    def __init__(self):
        self.days = (ASOF - WS).days
        cum = [0.0]
        for i in range(self.days):
            d = WS + dt.timedelta(days=i)
            w = DOW_W[d.weekday()] * MONTH_W[d.month - 1] * (1 + 0.015 * (i / 30))
            cum.append(cum[-1] + w)
        self.cum = cum

    def pick(self, rng, lo, hi):
        i0 = max(0, (lo - WS).days)
        i1 = min(self.days - 1, (hi - WS).days)
        if i1 < i0:
            return None
        u = self.cum[i0] + rng.random() * (self.cum[i1 + 1] - self.cum[i0])
        i = min(max(bisect.bisect_right(self.cum, u) - 1, i0), i1)
        return WS + dt.timedelta(days=i)


class Names:
    def __init__(self, rng):
        self.rng = rng
        self.emails = set()
        self.people = set()

    def person(self, unique=False):
        r = self.rng
        for _ in range(200):
            first = r.choice(FIRST_A) + r.choice(FIRST_B)
            last = r.choice(LAST_A) + r.choice(LAST_B)
            if not unique or (first, last) not in self.people:
                self.people.add((first, last))
                return first, last
        raise RuntimeError("name pool exhausted")

    def email(self, first, last, domain):
        base = f"{first}.{last}".lower()
        e, n = f"{base}@{domain}", 1
        while e in self.emails:
            n += 1
            e = f"{base}{n}@{domain}"
        self.emails.add(e)
        return e


def assign_ids(rows, prefix, width, key):
    rows.sort(key=key)
    for i, r in enumerate(rows, 1):
        r["id"] = f"{prefix}-{i:0{width}d}"


def build(seed: int = 7, scale: str = "small") -> Graph:
    cfg = SCALES[scale]
    g = Graph()
    names = Names(_rng(seed, scale, "names"))
    picker = DayPicker()

    # ---------------------------------------------------------------- products & features
    products, features, feat_product = [], [], {}
    for name, cat, launched, price, _w in PRODUCTS:
        p = g.add(
            "Product",
            dict(
                id=f"PRD-{len(products) + 1:02d}",
                name=name,
                category=cat,
                launched_on=launched,
                list_price_per_seat=price,
            ),
        )
        products.append(p)
    rf = _rng(seed, scale, "features")
    for p in products:
        for fname in FEATURES[p["name"]]:
            status = "planned" if fname in PLANNED else "beta" if fname in BETA else "ga"
            rel = None if status == "planned" else add_months(p["launched_on"], rf.randrange(2, 50))
            if rel and rel >= ASOF:
                rel = ASOF - dt.timedelta(days=rf.randrange(30, 200))
            tags = rf.sample(
                ["self-serve", "admin", "api", "compliance", "reporting", "integration", "mobile"],
                rf.randrange(1, 4),
            )
            if fname in UNIMPLEMENTED_GA:
                tags = ["legacy", "deprecated"]
            f = g.add(
                "Feature",
                dict(
                    id=f"FEA-{len(features) + 1:03d}",
                    name=fname,
                    description=f"{fname} in {p['name']}",
                    released_on=rel,
                    status=status,
                    tags=sorted(tags),
                ),
            )
            features.append(f)
            feat_product[f["id"]] = p
            g.rel("HAS_FEATURE", "Product", p, "Feature", f)

    # ---------------------------------------------------------------- teams & employees
    re_ = _rng(seed, scale, "employees")
    teams = {}

    def team(name, function):
        t = g.add(
            "Team",
            dict(
                id=f"TEAM-{len(g.nodes.get('Team', [])) + 1:02d}",
                name=name,
                function=function,
                created_on=dt.date(2016 + re_.randrange(0, 9), re_.randrange(1, 13), 1),
            ),
        )
        teams[name] = t
        return t

    emps = []

    def employee(role, dept, tm, mgr, hire_lo, hire_hi, domain="larkspur.example", unique=True):
        first, last = names.person(unique=True)
        span = (hire_hi - hire_lo).days
        hired = hire_lo + dt.timedelta(days=int(span * (re_.random() ** 0.8)))
        e = g.add(
            "Employee",
            dict(
                id="",
                name=f"{first} {last}",
                email=names.email(first, last, domain),
                role=role,
                department=dept,
                hired_on=hired,
                left_on=None,
                active=True,
                on_call=False,
                office=re_.choice(CITIES),
            ),
        )
        g.rel("MEMBER_OF", "Employee", e, "Team", tm)
        if mgr is not None:
            g.rel("REPORTS_TO", "Employee", e, "Employee", mgr)
        e["_team"], e["_mgr"] = tm["name"], mgr
        emps.append(e)
        return e

    d16, d19, d26 = dt.date(2016, 1, 1), dt.date(2019, 1, 1), dt.date(2026, 9, 15)
    exec_t = team("Executive", "executive")
    ceo = employee("Chief Executive Officer", "executive", exec_t, None, d16, dt.date(2016, 6, 1))
    cto = employee("Chief Technology Officer", "engineering", exec_t, ceo, d16, dt.date(2017, 6, 1))
    vp_sup = employee("VP Support", "support", exec_t, ceo, d16, dt.date(2018, 6, 1))
    vp_cs = employee(
        "VP Customer Success", "customer-success", exec_t, ceo, d16, dt.date(2018, 6, 1)
    )
    vp_prod = employee("VP Product", "product", exec_t, ceo, d16, dt.date(2018, 6, 1))

    eng_names = (
        ENG_TEAMS[: cfg["eng_teams"]]
        if cfg["eng_teams"] <= len(ENG_TEAMS)
        else ENG_TEAMS + [f"{n} II" for n in ENG_TEAMS][: cfg["eng_teams"] - len(ENG_TEAMS)]
    )
    eng_teams, eng_mgrs = [], []
    n_dirs = max(1, math.ceil(len(eng_names) / 4))
    eng_dirs = [
        employee("Director of Engineering", "engineering", exec_t, cto, d16, dt.date(2020, 1, 1))
        for _ in range(n_dirs)
    ]
    for i, tn in enumerate(eng_names):
        t = team(tn, "engineering")
        eng_teams.append(t)
        m = employee(
            "Engineering Manager", "engineering", t, eng_dirs[i % n_dirs], d16, dt.date(2022, 1, 1)
        )
        eng_mgrs.append(m)
        size = max(3, cfg["team_size"] + re_.randrange(-2, 3))
        for _ in range(size):
            role = re_.choices(
                ["Software Engineer", "Senior Software Engineer", "Staff Engineer", "QA Engineer"],
                [40, 35, 8, 17],
            )[0]
            employee(role, "engineering", t, m, d19, d26)
    sre_t = team("Site Reliability", "sre")
    dir_infra = employee(
        "Director of Infrastructure", "engineering", exec_t, cto, d16, dt.date(2020, 1, 1)
    )
    sre_m = employee("SRE Manager", "sre", sre_t, dir_infra, d16, dt.date(2022, 1, 1))
    for _ in range(cfg["sres"]):
        employee("Site Reliability Engineer", "sre", sre_t, sre_m, d19, d26)
    dir_sup = employee("Director of Support", "support", exec_t, vp_sup, d16, dt.date(2020, 1, 1))
    t1, t2 = team("Support Tier 1", "support"), team("Support Tier 2", "support")
    m1 = employee("Support Manager", "support", t1, dir_sup, d16, dt.date(2022, 1, 1))
    m2 = employee("Support Manager", "support", t2, dir_sup, d16, dt.date(2022, 1, 1))
    n2 = max(3, cfg["agents"] // 4)
    for _ in range(cfg["agents"] - n2):
        employee("Support Agent", "support", t1, m1, d19, d26)
    for _ in range(n2):
        employee("Senior Support Engineer", "support", t2, m2, d19, d26)
    dir_cs = employee(
        "Director of Customer Success", "customer-success", exec_t, vp_cs, d16, dt.date(2020, 1, 1)
    )
    cs_t = team("Customer Success", "customer-success")
    n_csm_mgr = max(1, cfg["csms"] // 10 + 1)
    cs_mgrs = [
        employee("CS Manager", "customer-success", cs_t, dir_cs, d16, dt.date(2022, 1, 1))
        for _ in range(n_csm_mgr)
    ]
    for i in range(cfg["csms"]):
        employee(
            "Customer Success Manager", "customer-success", cs_t, cs_mgrs[i % n_csm_mgr], d19, d26
        )
    pm_t = team("Product Management", "product")
    head_prod = employee("Head of Product", "product", pm_t, vp_prod, d16, dt.date(2021, 1, 1))
    for _ in range(max(3, cfg["eng_teams"] // 2)):
        employee("Product Manager", "product", pm_t, head_prod, d19, d26)

    def ics(tm_name, role=None):
        return [e for e in emps if e["_team"] == tm_name and (role is None or e["role"] == role)]

    agents = [e for e in emps if e["role"] in ("Support Agent", "Senior Support Engineer")]
    csms = [e for e in emps if e["role"] == "Customer Success Manager"]
    sres = [e for e in emps if e["role"] == "Site Reliability Engineer"]
    engineers = [
        e
        for e in emps
        if e["department"] == "engineering"
        and e["role"]
        in ("Software Engineer", "Senior Software Engineer", "Staff Engineer", "QA Engineer")
    ]
    # ordinary leavers (about 4% of individual contributors)
    for e in emps:
        if e in agents + csms + sres + engineers and re_.random() < 0.04:
            lo = max(e["hired_on"] + dt.timedelta(days=120), WS)
            if lo < ASOF - dt.timedelta(days=100):
                e["left_on"] = lo + dt.timedelta(
                    days=re_.randrange(0, (ASOF - dt.timedelta(days=100) - lo).days)
                )
                e["active"] = False

    # deliberate wrinkles: named leavers whose work was never handed over
    def leaver(e, days_ago):
        e["left_on"] = ASOF - dt.timedelta(days=days_ago)
        e["active"] = False
        e["hired_on"] = min(e["hired_on"], dt.date(2023, 3, 1))
        return e

    sre_leaver = leaver(sres[-1], 20)  # still on call for a service
    agent_leaver = leaver(agents[0], 30)  # still handles open tickets
    csm_leaver = leaver(csms[-1], 60)  # still account manager for customers
    em_leaver = leaver(eng_mgrs[-1], 75)  # vacant manager seat: reports still point at them
    for e in (sre_leaver, agent_leaver, csm_leaver, em_leaver):
        e["_special"] = True

    def active_at(e, day):
        return e["hired_on"] <= day and (e["left_on"] is None or e["left_on"] > day)

    def pick_active(rng, pool, day, tries=8):
        for _ in range(tries):
            e = rng.choice(pool)
            if active_at(e, day):
                return e
        for e in pool:
            if active_at(e, day):
                return e
        return rng.choice(pool)

    # ---------------------------------------------------------------- services, repos, docs
    rs = _rng(seed, scale, "services")
    combos = [(n, r, t) for n in SVC_NOUN for r, t in SVC_ROLE]
    rs.shuffle(combos)
    chosen = sorted(combos[: cfg["services"]], key=lambda c: (c[2], c[0], c[1]))
    services = []
    for n, r, t in chosen:
        lifecycle = rs.choices(["production", "deprecated", "experimental"], [88, 6, 6])[0]
        s = g.add(
            "Service",
            dict(
                id=f"SVC-{len(services) + 1:03d}",
                name=f"{n}-{r}",
                tier=t,
                language=rs.choice(LANGS),
                lifecycle=lifecycle,
                slo_target=rs.choice([99.5, 99.9, 99.95, 99.99])
                if t <= 1
                else rs.choice([99.0, 99.5, 99.9]),
                description=f"{r} component of the {n} stack",
            ),
        )
        s["_deps"], s["_rdeps"], s["_feats"] = [], [], []
        services.append(s)
    for i, s in enumerate(services):
        lower = [x for x in services[:i] if x["tier"] < s["tier"]]
        if not lower:
            continue
        k = min(len(lower), rs.choices([1, 2, 3], [45, 40, 15])[0])
        picked = []
        for _ in range(k):
            w = [1 + len(x["_rdeps"]) for x in lower]
            x = rs.choices(lower, w)[0]
            if x not in picked:
                picked.append(x)
        for x in picked:
            s["_deps"].append(x)
            x["_rdeps"].append(s)
            g.rel(
                "DEPENDS_ON",
                "Service",
                s,
                "Service",
                x,
                {"kind": "hard" if rs.random() < 0.7 else "soft"},
            )
    # feature -> service coverage
    impl = [f for f in features if f["status"] != "planned" and f["name"] not in UNIMPLEMENTED_GA]
    host = [s for s in services if s["tier"] >= 1]
    order = impl[:]
    rs.shuffle(order)
    for i, f in enumerate(order):
        hosts = {host[i % len(host)]["id"]: host[i % len(host)]}
        if rs.random() < 0.3:
            h2 = rs.choice(host)
            hosts[h2["id"]] = h2
        for h in hosts.values():
            h["_feats"].append(f)
            g.rel("IMPLEMENTS", "Service", h, "Feature", f)
    # ownership: tier 0 -> SRE, others round-robin over engineering teams; one orphan service
    orphan = next(
        s for s in reversed(services) if s["tier"] == 2 and s["lifecycle"] != "deprecated"
    )
    orphan["description"] = "owner team dissolved in the 2025 reorg; nobody has picked it up"
    orphan["lifecycle"] = "production"
    rot = 0
    for s in services:
        if s is orphan:
            s["_team"] = None
            continue
        t = sre_t if s["tier"] == 0 else eng_teams[rot % len(eng_teams)]
        rot += 0 if s["tier"] == 0 else 1
        s["_team"] = t
        g.rel("OWNS", "Team", t, "Service", s)
    g.notes["orphan_service"] = orphan["name"]
    # repos
    repos, repo_of = [], {}
    for s in services:
        if (
            repos
            and rs.random() < 0.2
            and s["_team"] is not None
            and repo_of.get(services[services.index(s) - 1]["id"]) is not None
        ):
            rp = repo_of[
                services[services.index(s) - 1]["id"]
            ]  # monorepo shared with the previous service
        else:
            rp = g.add(
                "Repo",
                dict(
                    id=f"REPO-{len(repos) + 1:03d}",
                    name=s["name"],
                    language=s["language"],
                    created_on=dt.date(
                        2017 + rs.randrange(0, 9), rs.randrange(1, 13), rs.randrange(1, 28)
                    ),
                    archived=s["lifecycle"] == "deprecated" and rs.random() < 0.7,
                    loc=int(math.exp(rs.gauss(10.2, 0.8))),
                ),
            )
            repos.append(rp)
        repo_of[s["id"]] = rp
        g.rel("HAS_REPO", "Service", s, "Repo", rp)
    if not any(s["lifecycle"] == "deprecated" for s in services):
        next(s for s in services if s["tier"] == 2 and s is not orphan)["lifecycle"] = "deprecated"
    dep_svc = next(s for s in services if s["lifecycle"] == "deprecated")
    repo_of[dep_svc["id"]]["archived"] = True  # wrinkle: a service still points at an archived repo
    for i in range(max(2, len(services) // 7)):  # libraries and tools with no service
        repos.append(
            g.add(
                "Repo",
                dict(
                    id=f"REPO-{len(repos) + 1:03d}",
                    name=f"{rs.choice(SVC_NOUN)}-{rs.choice(['sdk', 'cli', 'lib', 'tools'])}-{i}",
                    language=rs.choice(LANGS),
                    created_on=dt.date(2018 + rs.randrange(0, 8), rs.randrange(1, 13), 5),
                    archived=rs.random() < 0.2,
                    loc=int(math.exp(rs.gauss(9.0, 0.7))),
                ),
            )
        )
    docs = []
    runbook_of = {}

    def doc(kind, title, s, author_pool):
        d = g.add(
            "Doc",
            dict(
                id="",
                title=title,
                kind=kind,
                updated_on=dt.date(
                    2022 + rs.randrange(0, 5), rs.randrange(1, 13), rs.randrange(1, 28)
                ),
                url=f"https://docs.larkspur.example/{kind}/{len(docs) + 1}",
            ),
        )
        if d["updated_on"] >= ASOF:
            d["updated_on"] = ASOF - dt.timedelta(days=rs.randrange(5, 90))
        docs.append(d)
        g.rel("DOCUMENTS", "Doc", d, "Service", s)
        if author_pool:
            g.rel("AUTHORED_BY", "Doc", d, "Employee", rs.choice(author_pool))
        return d

    for s in services:
        pool = ics(s["_team"]["name"]) if s["_team"] else []
        pool = [e for e in pool if e["role"] != "Engineering Manager" or True]
        if s is not orphan and rs.random() < 0.72:
            runbook_of[s["id"]] = doc("runbook", f"{s['name']}: restart and failover", s, pool)
        if rs.random() < 0.35:
            doc("design-doc", f"{s['name']} design overview", s, pool)
        if rs.random() < 0.2:
            doc("howto", f"How to roll back {s['name']}", s, pool)
    g.notes["services_without_runbook"] = [s["name"] for s in services if s["id"] not in runbook_of]

    # on-call rotations
    for s in services:
        pool = ics(s["_team"]["name"]) if s["_team"] else sres
        pool = [
            e
            for e in pool
            if e["role"]
            in (
                "Software Engineer",
                "Senior Software Engineer",
                "Staff Engineer",
                "Site Reliability Engineer",
            )
            and e["active"]
            and not e.get("_special")
        ]
        if s["tier"] <= 1:
            pool = pool + [e for e in sres if e["active"] and not e.get("_special")]
        for e in rs.sample(pool, min(len(pool), 2 if s["tier"] <= 1 else 1)):
            e["on_call"] = True
            g.rel(
                "ON_CALL_FOR",
                "Employee",
                e,
                "Service",
                s,
                {
                    "since": max(e["hired_on"], dt.date(2024, 1, 1))
                    + dt.timedelta(days=rs.randrange(0, 300))
                },
            )
    tier1 = next(s for s in services if s["tier"] == 1)
    sre_leaver["on_call"] = True
    g.rel("ON_CALL_FOR", "Employee", sre_leaver, "Service", tier1, {"since": dt.date(2025, 6, 1)})
    g.notes["sre_leaver_service"] = tier1["name"]

    # ---------------------------------------------------------------- deployments & incidents
    rd = _rng(seed, scale, "deploys")
    dep_by_svc = {s["id"]: [] for s in services}
    bad_weeks = {
        WS + dt.timedelta(days=7 * rd.randrange(0, (ASOF - WS).days // 7)) for _ in range(5)
    }
    bad_weeks = sorted(bad_weeks)
    dow_dep = [1.0, 1.0, 1.0, 1.0, 0.6, 0.04, 0.03]

    def dep_day(lo, hi):
        for _ in range(30):
            d = lo + dt.timedelta(days=rd.randrange(0, max(1, (hi - lo).days)))
            if rd.random() < dow_dep[d.weekday()]:
                return d
        return lo

    deployments, incidents = [], []
    for s in services:
        n = max(
            3,
            int(
                round(
                    math.exp(rd.gauss(math.log(cfg["deploys"]), 0.55))
                    * (1.4 if s["tier"] >= 2 else 1.0)
                )
            ),
        )
        hi = ASOF - dt.timedelta(days=1)
        if s["lifecycle"] == "deprecated":
            n = max(2, n // 4)
            hi = dt.date(2025, 9, 1)
        for _ in range(n):
            day = dep_day(WS, hi)
            d = g.add(
                "Deployment",
                dict(
                    id="",
                    version="",
                    deployed_at=dt_at(day, rd, list(range(9, 18)), [4, 8, 10, 8, 4, 8, 9, 8, 4]),
                    status="succeeded",
                    environment="production" if rd.random() < 0.85 else "staging",
                    duration_s=int(math.exp(rd.gauss(5.3, 0.5))),
                    commit_count=1 + int(math.exp(rd.gauss(1.5, 0.8))),
                    _svc=s,
                ),
            )
            dep_by_svc[s["id"]].append(d)
            deployments.append(d)
    tier_sev = {
        0: [0.15, 0.3, 0.35, 0.2],
        1: [0.15, 0.3, 0.35, 0.2],
        2: [0.06, 0.2, 0.4, 0.34],
        3: [0.1, 0.25, 0.4, 0.25],
    }
    sev_med = {"SEV1": 150, "SEV2": 90, "SEV3": 60, "SEV4": 40}

    def new_incident(svc, start, cause):
        sev = rd.choices(["SEV1", "SEV2", "SEV3", "SEV4"], tier_sev[svc["tier"]])[0]
        dur = max(8, int(math.exp(rd.gauss(math.log(sev_med[sev]), 0.7))))
        end = start + dt.timedelta(minutes=dur)
        status = "resolved"
        if end >= ASOF_DT:
            end, status = (
                None,
                (
                    "open"
                    if sev in ("SEV1", "SEV2") and start > ASOF_DT - dt.timedelta(hours=12)
                    else "monitoring"
                ),
            )
        words = rd.choice(
            [
                "elevated 5xx errors",
                "high latency",
                "failed health checks",
                "queue backlog",
                "partial outage",
                "data lag",
            ]
        )
        i = g.add(
            "Incident",
            dict(
                id="",
                title=f"{svc['name']}: {words}",
                severity=sev,
                started_at=start,
                resolved_at=end,
                status=status,
                duration_minutes=dur if end else None,
                postmortem_done=False,
                summary=f"{svc['name']} showed {words}. "
                + (
                    "Traced to a recent deployment; mitigated by rollback or hotfix."
                    if cause
                    else "No code change identified; infrastructure or load related."
                ),
                _svc=svc,
                _cause=cause,
            ),
        )
        incidents.append(i)
        return i

    for d in deployments:
        d["_bad"] = False
    for d in sorted(deployments, key=lambda x: x["deployed_at"]):
        if d["environment"] != "production":
            continue
        p = 0.05
        if d["deployed_at"].weekday() == 4 and d["deployed_at"].hour >= 14:
            p *= 2.5
        if any(w <= d["deployed_at"].date() < w + dt.timedelta(days=7) for w in bad_weeks):
            p = 0.18
        if d["_svc"]["tier"] <= 1:
            p *= 1.3
        if rd.random() < p:
            d["_bad"] = True
            d["status"] = rd.choices(["rolled_back", "succeeded", "failed"], [45, 40, 15])[0]
            if rd.random() < 0.8:
                start = d["deployed_at"] + dt.timedelta(minutes=rd.randrange(3, 90))
                if start < ASOF_DT:
                    inc = new_incident(d["_svc"], start, d)
                    if rd.random() < 0.55:  # aftershock: rollback or hotfix deployment
                        t2 = start + dt.timedelta(minutes=rd.randrange(30, 360))
                        if t2 < ASOF_DT:
                            h = g.add(
                                "Deployment",
                                dict(
                                    id="",
                                    version="",
                                    deployed_at=t2,
                                    status="succeeded",
                                    environment="production",
                                    duration_s=int(math.exp(rd.gauss(5.0, 0.4))),
                                    commit_count=1,
                                    _svc=d["_svc"],
                                    _bad=False,
                                ),
                            )
                            dep_by_svc[d["_svc"]["id"]].append(h)
                            deployments.append(h)
        else:
            r = rd.random()
            d["status"] = "failed" if r < 0.02 else "rolled_back" if r < 0.035 else "succeeded"
    n_bg = int(len([i for i in incidents]) * 0.3) + 2
    crit = [s for s in services if s["lifecycle"] != "deprecated"]
    for _ in range(n_bg):
        s = rd.choices(crit, [1 + 2 * (s["tier"] <= 1) for s in crit])[0]
        day = WS + dt.timedelta(days=rd.randrange(0, (ASOF - WS).days))
        start = dt_at(day, rd, list(range(0, 24)), [1] * 24)
        new_incident(s, start, None)
    # versions per service, in time order
    for s in services:
        ver = [rd.randrange(1, 4), rd.randrange(0, 12), rd.randrange(0, 9)]
        for d in sorted(dep_by_svc[s["id"]], key=lambda x: x["deployed_at"]):
            r = rd.random()
            if r < 0.05:
                ver = [ver[0] + 1, 0, 0]
            elif r < 0.3:
                ver = [ver[0], ver[1] + 1, 0]
            else:
                ver[2] += 1
            d["version"] = f"{ver[0]}.{ver[1]}.{ver[2]}"
    assign_ids(deployments, "DEP", 6, lambda d: (d["deployed_at"], d["_svc"]["id"]))
    assign_ids(incidents, "INC", 4, lambda i: (i["started_at"], i["_svc"]["id"]))
    for d in deployments:
        g.rel("OF_SERVICE", "Deployment", d, "Service", d["_svc"])
        pool = ics(d["_svc"]["_team"]["name"]) if d["_svc"]["_team"] else ics("Platform Core")
        pool = [
            e
            for e in pool
            if e["role"]
            in (
                "Software Engineer",
                "Senior Software Engineer",
                "Staff Engineer",
                "Site Reliability Engineer",
            )
        ] or engineers
        g.rel(
            "DEPLOYED_BY",
            "Deployment",
            d,
            "Employee",
            pick_active(rd, pool, d["deployed_at"].date()),
        )
    for i in incidents:
        s = i["_svc"]
        affected = [s]
        for x in s["_rdeps"]:
            if (
                rd.random() < (0.55 if i["severity"] in ("SEV1", "SEV2") else 0.2)
                and len(affected) < 4
            ):
                affected.append(x)
        i["_affected"] = affected
        for a in affected:
            g.rel("AFFECTS", "Incident", i, "Service", a)
        if i["_cause"] is not None:
            g.rel("CAUSED_BY", "Incident", i, "Deployment", i["_cause"])
        g.rel(
            "LED_BY",
            "Incident",
            i,
            "Employee",
            pick_active(
                rd, sres + engineers[: max(5, len(engineers) // 4)], i["started_at"].date()
            ),
        )
        rb = runbook_of.get(s["id"])
        if rb is not None and rd.random() < 0.6:
            g.rel("RESOLVED_USING", "Incident", i, "Doc", rb)
        old = i["started_at"] < ASOF_DT - dt.timedelta(days=30)
        if i["status"] == "resolved" and (
            (i["severity"] in ("SEV1", "SEV2") and rd.random() < 0.85)
            or (old and rd.random() < 0.3)
        ):
            i["postmortem_done"] = True
            pm = g.add(
                "Doc",
                dict(
                    id="",
                    title=f"Postmortem: {i['title']}",
                    kind="postmortem",
                    updated_on=i["resolved_at"].date() + dt.timedelta(days=rd.randrange(2, 20)),
                    url="",
                ),
            )
            if pm["updated_on"] >= ASOF:
                pm["updated_on"] = ASOF - dt.timedelta(days=1)
            docs.append(pm)
            g.rel("DOCUMENTS", "Doc", pm, "Service", s)
            g.rel("HAS_POSTMORTEM", "Incident", i, "Doc", pm)
    assign_ids(docs, "DOC", 5, lambda d: (d["kind"] != "runbook", d["kind"], d["title"]))
    for d in docs:
        if not d["url"]:
            d["url"] = f"https://docs.larkspur.example/postmortem/{d['id'].lower()}"

    # ---------------------------------------------------------------- customers, contacts, subscriptions, invoices
    rc = _rng(seed, scale, "customers")
    combos = [(a, b, c) for a in CO_A for b in CO_B for c in CO_C]
    combos = sorted(set(combos))
    rc.shuffle(combos)
    customers, contacts, subs, invoices = [], [], [], []
    prod_w = [p[4] for p in PRODUCTS]
    forced_overdue = False
    sub_index = {p["id"]: [] for p in products}  # product -> [(customer, start, end)]
    for ci in range(cfg["customers"]):
        a, b, c_ = (
            combos[ci]
            if ci < len(combos)
            else (combos[ci % len(combos)][0], combos[ci % len(combos)][1], f"Group {ci}")
        )
        nm = " ".join(x for x in (a, b, c_) if x)
        slug = (a + b + c_).lower().replace(" ", "")
        size = min(3_000_000, max(1500, math.exp(rc.gauss(math.log(22000), 1.25))))
        seg = (
            "Enterprise"
            if size >= 250_000
            else "Mid-Market"
            if size >= 60_000
            else "SMB"
            if size >= 12_000
            else "Startup"
        )
        tier = rc.choices(
            ["starter", "team", "business", "enterprise"],
            {
                "Startup": [70, 25, 5, 0],
                "SMB": [25, 45, 28, 2],
                "Mid-Market": [5, 25, 55, 15],
                "Enterprise": [0, 5, 30, 65],
            }[seg],
        )[0]
        region = rc.choices(["NA", "EMEA", "APAC", "LATAM"], [50, 28, 15, 7])[0]
        trial = rc.random() < 0.03
        if trial:
            signed = ASOF - dt.timedelta(days=rc.randrange(2, 21))
        else:
            signed = dt.date(2019, 1, 1) + dt.timedelta(
                days=int(
                    (ASOF - dt.timedelta(days=60) - dt.date(2019, 1, 1)).days * (rc.random() ** 0.7)
                )
            )
        churned = None
        if (
            not trial
            and rc.random()
            < {"Startup": 0.16, "SMB": 0.11, "Mid-Market": 0.07, "Enterprise": 0.03}[seg]
        ):
            lo = max(signed + dt.timedelta(days=120), dt.date(2025, 1, 1))
            hi = ASOF - dt.timedelta(days=15)
            if lo < hi:
                churned = lo + dt.timedelta(days=rc.randrange(0, (hi - lo).days))
        cu = g.add(
            "Customer",
            dict(
                id="",
                name=nm,
                domain=f"{slug}.example",
                segment=seg,
                region=region,
                plan_tier=tier,
                arr=0.0,
                peak_arr=0.0,
                signed_on=signed,
                status="trial" if trial else "churned" if churned else "active",
                churned_on=churned,
                industry=rc.choice(INDUSTRIES),
                employee_count=int(max(3, size / rc.uniform(2500, 9000))),
            ),
        )
        customers.append(cu)
        nprod = (
            1
            if trial
            else {
                "Startup": rc.choices([1, 2], [80, 20])[0],
                "SMB": rc.choices([1, 2], [65, 35])[0],
                "Mid-Market": rc.choices([2, 3], [60, 40])[0],
                "Enterprise": rc.choices([2, 3, 4, 5], [30, 35, 25, 10])[0],
            }[seg]
        )
        chosen_p = []
        while len(chosen_p) < nprod:
            p = rc.choices(products, prod_w)[0]
            if p not in chosen_p:
                chosen_p.append(p)
        shares = [rc.random() + 0.3 for _ in chosen_p]
        tot = sum(shares)
        cu_subs = []
        for p, sh in zip(chosen_p, shares, strict=True):
            price = p["list_price_per_seat"] * TIER_MULT[tier]
            seats = max(1, int(round(sh / tot * size / 12 / price)))
            if trial:
                seats = rc.randrange(3, 15)
            disc = rc.choice([0, 0, 0.05, 0.1, 0.15])
            end_cap = churned or ASOF
            start = signed if not cu_subs else signed + dt.timedelta(days=rc.randrange(0, 400))
            start = (
                min(start, end_cap - dt.timedelta(days=30))
                if churned
                else min(start, ASOF - dt.timedelta(days=3 if trial else 5))
            )
            start = max(start, signed)
            cyc = (
                "annual"
                if rc.random() < (0.55 if seg in ("Enterprise", "Mid-Market") else 0.25)
                else "monthly"
            )
            mrr = 0.0 if trial else round(seats * price * (1 - disc), 2)
            sb = g.add(
                "Subscription",
                dict(
                    id="",
                    plan_tier=tier,
                    status="trial" if trial else "active",
                    start_date=start,
                    end_date=None,
                    seats=seats,
                    mrr=mrr,
                    billing_cycle=cyc,
                    auto_renew=rc.random() < 0.85,
                    renewal_date=None,
                ),
            )
            sb["_cu"], sb["_p"] = cu, p
            if churned:
                sb["status"], sb["end_date"] = "cancelled", churned
            elif not trial and len(chosen_p) > 1 and rc.random() < 0.12 and cu_subs != []:
                e = start + dt.timedelta(days=rc.randrange(90, 400))
                if e < ASOF - dt.timedelta(days=10):
                    sb["status"], sb["end_date"] = "cancelled", e
            if sb["status"] in ("active", "trial"):
                if trial:
                    sb["renewal_date"] = start + dt.timedelta(days=30)
                elif cyc == "annual":
                    n = 0
                    while add_months(start, 12 * n) <= ASOF:
                        n += 1
                    sb["renewal_date"] = add_months(start, 12 * n)
                else:
                    n = 0
                    while add_months(start, n) <= ASOF:
                        n += 1
                    sb["renewal_date"] = add_months(start, n)
            cu_subs.append(sb)
            subs.append(sb)
            g.rel("HAS_SUBSCRIPTION", "Customer", cu, "Subscription", sb)
            g.rel("FOR_PRODUCT", "Subscription", sb, "Product", p)
            if not trial:
                sub_index[p["id"]].append((cu, start, sb["end_date"]))
        cu["peak_arr"] = round(sum(s["mrr"] for s in cu_subs) * 12, 2)
        cu["arr"] = round(sum(s["mrr"] for s in cu_subs if s["status"] == "active") * 12, 2)
        cu["_subs"], cu["_prods"] = cu_subs, [p for p in chosen_p]
        # contacts
        ncon = (
            0
            if ((rc.random() < 0.015 or ci == 7) and not trial)
            else {
                "Startup": 1,
                "SMB": rc.randrange(1, 3),
                "Mid-Market": rc.randrange(2, 5),
                "Enterprise": rc.randrange(3, 9),
            }[seg]
        )
        cu["_contacts"] = []
        for k in range(ncon):
            f, last = names.person()
            ct = g.add(
                "Contact",
                dict(
                    id="",
                    name=f"{f} {last}",
                    email=names.email(f, last, cu["domain"]),
                    is_primary=k == 0,
                    title=rc.choice(
                        [
                            "IT Manager",
                            "Operations Lead",
                            "Head of Support",
                            "VP Operations",
                            "Systems Administrator",
                            "Finance Controller",
                            "Engineering Director",
                            "Office Manager",
                        ]
                    ),
                ),
            )
            contacts.append(ct)
            cu["_contacts"].append(ct)
            g.rel("CONTACT_AT", "Contact", ct, "Customer", cu)
        # invoices
        for sb in cu_subs:
            if sb["status"] == "trial":
                continue
            last = sb["end_date"] or ASOF
            step = 12 if sb["billing_cycle"] == "annual" else 1
            n = 0
            while True:
                issued = add_months(sb["start_date"], n * step)
                if issued >= last or issued >= ASOF:
                    break
                n += 1
                if issued < WS:
                    continue
                due = issued + dt.timedelta(days=30)
                amount = round(sb["mrr"] * step, 2)
                is_last = add_months(sb["start_date"], n * step) >= last
                if due > ASOF:
                    st = "open" if rc.random() < 0.7 else "paid"
                else:
                    r = rc.random()
                    bad = 0.14 if (churned and is_last) else 0.025
                    if churned and is_last and not forced_overdue:
                        bad, forced_overdue = (
                            1.0,
                            True,
                        )  # wrinkle: at least one churned customer still owes its last invoice
                    st = (
                        "overdue"
                        if r < bad
                        else "void"
                        if r < bad + 0.012
                        else "refunded"
                        if r < bad + 0.024
                        else "paid"
                    )
                paid = None
                if st in ("paid", "refunded"):
                    paid = min(
                        issued + dt.timedelta(days=max(1, int(rc.gauss(14, 8)))),
                        ASOF - dt.timedelta(days=1),
                    )
                inv = g.add(
                    "Invoice",
                    dict(
                        id="",
                        number="",
                        status=st,
                        amount=amount,
                        currency="USD",
                        issued_on=issued,
                        due_on=due,
                        paid_on=paid,
                        _sb=sb,
                    ),
                )
                invoices.append(inv)
    assign_ids(subs, "SUB", 6, lambda s: (s["start_date"], s["_cu"]["name"], s["_p"]["id"]))
    assign_ids(customers, "CUS", 5, lambda c: (c["signed_on"], c["name"]))
    assign_ids(contacts, "CON", 6, lambda c: c["email"])
    assign_ids(
        invoices,
        "INV",
        6,
        lambda i: (i["issued_on"], i["_sb"]["_cu"]["name"], i["_sb"]["_p"]["id"]),
    )
    for inv in invoices:
        inv["number"] = f"L-{inv['issued_on'].year}-{inv['id'][4:]}"
        g.rel("HAS_INVOICE", "Subscription", inv["_sb"], "Invoice", inv)
    # account managers (Enterprise, Mid-Market, and some SMB); leaver CSM keeps a few active customers
    ra = _rng(seed, scale, "accounts")
    active_csms = [e for e in csms if e["active"]]
    for cu in customers:
        if cu["segment"] in ("Enterprise", "Mid-Market") or (
            cu["segment"] == "SMB" and ra.random() < 0.35
        ):
            m = ra.choice(active_csms)
            g.rel("ACCOUNT_MANAGER", "Customer", cu, "Employee", m)
            cu["_csm"] = m
    stuck = [
        c
        for c in customers
        if c["status"] == "active" and c["segment"] in ("Enterprise", "Mid-Market")
    ][:4]
    for c_ in stuck:
        rels = g.rels["ACCOUNT_MANAGER"][2]
        for k, (a, _b, p) in enumerate(rels):
            if a is c_:
                rels[k] = (a, csm_leaver, p)
    g.notes["csm_leaver_customers"] = [c["id"] for c in stuck]

    # ---------------------------------------------------------------- tickets
    rt = _rng(seed, scale, "tickets")
    tickets = []
    prio_w = {
        "Enterprise": [8, 28, 52, 12],
        "Mid-Market": [5, 22, 55, 18],
        "SMB": [4, 18, 56, 22],
        "Startup": [3, 15, 57, 25],
    }
    res_med = {"urgent": 180, "high": 600, "normal": 1700, "low": 4000}
    t1_agents = [e for e in agents if e["_team"] == "Support Tier 1"]
    t2_agents = [e for e in agents if e["_team"] == "Support Tier 2"]

    def make_ticket(cu, feat, day, incident=None, when=None):
        prod_ = feat_product[feat["id"]]
        opened = when or dt_at(day, rt)
        pr = rt.choices(["urgent", "high", "normal", "low"], prio_w[cu["segment"]])[0]
        if incident is not None:
            pr = "urgent" if incident["severity"] == "SEV1" and rt.random() < 0.5 else "high"
        subj, tag = (
            (rt.choice(INCIDENT_SUBJECTS), "outage")
            if incident is not None
            else rt.choice(SUBJECTS)
        )
        res = max(15, int(math.exp(rt.gauss(math.log(res_med[pr]), 0.9))))
        closed = opened + dt.timedelta(minutes=res)
        if incident is not None and incident["resolved_at"]:
            closed = max(
                closed, incident["resolved_at"] + dt.timedelta(minutes=rt.randrange(10, 240))
            )
            res = int((closed - opened).total_seconds() // 60)
        pool = (
            t2_agents if pr in ("urgent", "high") and rt.random() < 0.5 and t2_agents else t1_agents
        )
        handler = pick_active(rt, pool, opened.date())
        status, rm, csat = "closed", res, None
        if closed >= ASOF_DT:
            closed, rm = None, None
            status = rt.choices(["open", "pending", "escalated"], [55, 30, 15])[0]
        else:
            if closed >= ASOF_DT - dt.timedelta(days=7):
                status = "resolved"
            if rt.random() < 0.4:
                csat = max(1, min(5, int(round(rt.gauss(4.3 - min(1.5, res / 6000), 0.8)))))
        t = g.add(
            "Ticket",
            dict(
                id="",
                subject=subj.format(f=feat["name"]),
                priority=pr,
                status=status,
                channel=rt.choices(["email", "portal", "chat", "phone"], [45, 25, 22, 8])[0],
                opened_at=opened,
                closed_at=closed,
                resolution_minutes=rm,
                first_response_minutes=max(
                    1,
                    int(
                        math.exp(
                            rt.gauss(
                                math.log({"urgent": 12, "high": 45, "normal": 180, "low": 480}[pr]),
                                0.8,
                            )
                        )
                    ),
                ),
                csat=csat,
                tags=sorted(
                    {
                        tag,
                        rt.choice(["customer-reported", "monitoring-alert", "renewal-risk", "vip"]),
                    }
                )
                if incident is None
                else ["outage", "incident-linked"],
                _cu=cu,
                _feat=feat,
                _prod=prod_,
                _handler=handler,
                _inc=incident,
            ),
        )
        tickets.append(t)
        return t

    for cu in customers:
        if cu["status"] == "trial" or not cu["_prods"]:
            continue
        lo = max(cu["signed_on"], WS)
        hi = (cu["churned_on"] or ASOF) - dt.timedelta(days=1)
        if hi < lo:
            continue
        months = max(0.3, (hi - lo).days / 30.4)
        lam = (
            cfg["tpm"]
            * months
            * (max(cu["peak_arr"], 2000) / 50000) ** 0.55
            * math.exp(rt.gauss(0, 0.6))
        )
        for _ in range(poisson(rt, lam)):
            day = picker.pick(rt, lo, hi)
            if day is None:
                continue
            prod_ = rt.choice(cu["_prods"])
            fl = [f for f in FEATURES[prod_["name"]] if f not in PLANNED]
            fname = rt.choices(fl, [1 + 2 * (k < 4) for k in range(len(fl))])[0]
            feat = next(f for f in features if f["name"] == fname)
            make_ticket(cu, feat, day)
    # incident bursts: customers of products whose features run on (or sit above) the affected services
    ri = _rng(seed, scale, "incident-tickets")
    feat_cache = {}

    def feats_for(s, depth=3):
        key = (s["id"], depth)
        if key not in feat_cache:
            out = list(s["_feats"])
            if not out and depth > 0:
                for x in s["_rdeps"]:
                    out += feats_for(x, depth - 1)
            feat_cache[key] = out
        return feat_cache[key]

    for inc in incidents:
        want = {
            "SEV1": ri.randrange(3, 14),
            "SEV2": ri.randrange(2, 7),
            "SEV3": ri.randrange(0, 3),
            "SEV4": ri.randrange(0, 2),
        }[inc["severity"]]
        fs = []
        for a in inc["_affected"]:
            fs += feats_for(a)
        if not fs or inc["started_at"].date() < WS:
            continue
        for _ in range(want):
            f = ri.choice(fs)
            cands = [
                c
                for (c, s, e) in sub_index[feat_product[f["id"]]["id"]]
                if s <= inc["started_at"].date() and (e is None or e >= inc["started_at"].date())
            ]
            if not cands:
                continue
            cu = ri.choice(cands)
            opened = inc["started_at"] + dt.timedelta(minutes=ri.randrange(2, 360))
            if opened >= ASOF_DT:
                continue
            make_ticket(cu, f, opened.date(), incident=inc, when=opened)
    # the leaver agent keeps open tickets; late-opened tickets of the leaver are reassigned
    assign_ids(tickets, "TKT", 6, lambda t: (t["opened_at"], t["_cu"]["name"], t["subject"]))
    lv = agent_leaver["left_on"]
    near = [
        t
        for t in tickets
        if lv - dt.timedelta(days=50) <= t["opened_at"].date() <= lv
        and t["_cu"]["status"] != "churned"
    ]
    take = near[:: max(1, len(near) // 6)][:6]
    for t in take:
        t["_handler"] = agent_leaver
        t["status"], t["closed_at"], t["resolution_minutes"], t["csat"] = (
            "pending",
            None,
            None,
            None,
        )
    g.notes["agent_leaver_open_tickets"] = len(take)
    # a few very old tickets that nobody closed
    old_open = [
        t
        for t in tickets
        if t["closed_at"] is None and t["opened_at"] < ASOF_DT - dt.timedelta(days=100)
    ]
    g.notes["stale_open_tickets"] = len(old_open)
    stale = [
        t
        for t in tickets
        if t["opened_at"] < ASOF_DT - dt.timedelta(days=120)
        and t["_inc"] is None
        and t["_handler"] is not agent_leaver
    ][::300]
    for t in stale:  # nobody ever closed these
        t["status"], t["closed_at"], t["resolution_minutes"], t["csat"] = (
            "pending",
            None,
            None,
            None,
        )
    # unassigned: a few recent open tickets with no handler
    unassigned = [
        t
        for t in tickets
        if t["status"] in ("open", "escalated") and t["_handler"] is not agent_leaver
    ][::9]
    for t in unassigned:
        t["_handler"] = None
    g.notes["unassigned_tickets"] = len(unassigned)
    comments = []
    rm_ = _rng(seed, scale, "comments")
    for t in tickets:
        cu = t["_cu"]
        g.rel("OPENED", "Customer", cu, "Ticket", t)
        if cu["_contacts"]:
            g.rel("REPORTED_BY", "Ticket", t, "Contact", rm_.choice(cu["_contacts"]))
        g.rel("ABOUT_PRODUCT", "Ticket", t, "Product", t["_prod"])
        g.rel("ABOUT_FEATURE", "Ticket", t, "Feature", t["_feat"])
        if t["_handler"] is not None:
            g.rel("HANDLED_BY", "Ticket", t, "Employee", t["_handler"])
        if t["_inc"] is not None:
            g.rel("LINKED_TO_INCIDENT", "Ticket", t, "Incident", t["_inc"])
        elif rm_.random() < 0.012:  # an agent noticed a related incident after the fact
            near_i = [
                i
                for i in incidents
                if abs((i["started_at"] - t["opened_at"]).total_seconds()) < 86400
                and t["_feat"] in [f for a in i["_affected"] for f in feats_for(a)]
            ]
            if near_i:
                g.rel("LINKED_TO_INCIDENT", "Ticket", t, "Incident", near_i[0])
        end = t["closed_at"] or min(
            ASOF_DT, t["opened_at"] + dt.timedelta(days=rm_.randrange(1, 15))
        )
        n = 1 + {"urgent": 3, "high": 2, "normal": 1, "low": 1}[t["priority"]] + rm_.randrange(0, 2)
        if t["status"] in ("open",) and rm_.random() < 0.5:
            n = 1
        span = max(60, int((end - t["opened_at"]).total_seconds() // 60))
        offs = sorted(rm_.randrange(1, span + 1) for _ in range(n))
        for k, off in enumerate(offs):
            cust = k % 2 == 0
            if k == 0:
                body, atype = f"{t['subject']}. {rm_.choice(DETAILS)}", "customer"
            elif cust:
                body, atype = rm_.choice(DETAILS), "customer"
            else:
                body, atype = rm_.choice(REPLIES), "agent"
            c_ = g.add(
                "TicketComment",
                dict(
                    id="",
                    body=body,
                    author_type=atype,
                    is_internal=False,
                    created_at=t["opened_at"] + dt.timedelta(minutes=off),
                    _t=t,
                ),
            )
            comments.append(c_)
            g.rel("HAS_COMMENT", "Ticket", t, "TicketComment", c_)
            if atype == "agent" and t["_handler"] is not None:
                g.rel("WRITTEN_BY", "TicketComment", c_, "Employee", t["_handler"])
        if t["priority"] in ("urgent", "high") and (
            t["status"] == "escalated" or rm_.random() < 0.35
        ):
            svcs = [s for s in services if t["_feat"] in s["_feats"] and s["_team"] is not None]
            if svcs:
                s = rm_.choice(svcs)
                pool = [e for e in ics(s["_team"]["name"]) if e["role"] != "Engineering Manager"]
                if pool:
                    eng = pick_active(rm_, pool, t["opened_at"].date())
                    c_ = g.add(
                        "TicketComment",
                        dict(
                            id="",
                            body=rm_.choice(INTERNAL),
                            author_type="agent",
                            is_internal=True,
                            created_at=t["opened_at"]
                            + dt.timedelta(minutes=rm_.randrange(5, span + 5)),
                            _t=t,
                        ),
                    )
                    comments.append(c_)
                    g.rel("HAS_COMMENT", "Ticket", t, "TicketComment", c_)
                    g.rel("WRITTEN_BY", "TicketComment", c_, "Employee", eng)
    assign_ids(comments, "TC", 6, lambda c: (c["_t"]["id"], c["created_at"]))

    # ---------------------------------------------------------------- finalize employee ids etc.
    assign_ids(emps, "EMP", 5, lambda e: (e["hired_on"], e["name"]))
    g.notes["agent_leaver"] = agent_leaver["id"]
    g.notes["csm_leaver"] = csm_leaver["id"]
    g.notes["em_leaver"] = em_leaver["id"]
    g.notes["sre_leaver"] = sre_leaver["id"]
    em_reports = sum(1 for a, b, p in g.rels["REPORTS_TO"][2] if b is em_leaver)
    g.notes["em_leaver_reports"] = em_reports
    return g


def rows_for_load(g: Graph):
    """Yield (label, [clean property dicts]) with internal keys removed and None dropped, in a stable order."""
    for label in sorted(g.nodes):
        yield (
            label,
            [
                {k: v for k, v in r.items() if not k.startswith("_") and v is not None}
                for r in g.nodes[label]
            ],
        )


def rel_rows(g: Graph, ids: dict | None = None):
    """Yield (type, start label, end label, rows). `ids` names the id property per label when
    it is not `id` (the cryptic twin)."""
    ids = ids or {}
    for typ in sorted(g.rels):
        sl, dl, lst = g.rels[typ]
        ka, kb = ids.get(sl, "id"), ids.get(dl, "id")
        yield typ, sl, dl, [{"a": a[ka], "b": b[kb], "p": p} for a, b, p in lst]
