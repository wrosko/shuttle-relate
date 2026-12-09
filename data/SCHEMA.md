# Larkspur graph schema

All data is synthetic. "Larkspur" is a fictional B2B software vendor; every person, customer and
domain is invented and every domain ends in `.example`.

Every node has a string `id` (`CUS-00001`, `TKT-000123`, ...) with a uniqueness constraint.
`Customer`, `Product`, `Feature`, `Service`, `Team` and `Employee` also have a unique `name`.
Dates are Cypher `DATE`, timestamps are naive `LOCALDATETIME` (compare with `localdatetime($iso)`;
`datetime($iso)` is timezone-aware and will not match). A property that is absent means "no value"
(Relate stores no nulls).

## Nodes

**Commercial**

| Label | Properties |
| --- | --- |
| Customer | id, name, domain, segment (Enterprise, Mid-Market, SMB, Startup), region (NA, EMEA, APAC, LATAM), plan_tier (starter, team, business, enterprise), arr FLOAT (current; 0.0 unless active), peak_arr FLOAT, signed_on DATE, status (active, churned, trial), churned_on DATE, industry, employee_count INT |
| Contact | id, name, email, title, is_primary BOOL |
| Subscription | id, plan_tier, status (active, cancelled, trial), start_date DATE, end_date DATE, renewal_date DATE (active and trial only), seats INT, mrr FLOAT, billing_cycle (monthly, annual), auto_renew BOOL |
| Invoice | id, number, status (paid, open, overdue, void, refunded), amount FLOAT, currency, issued_on DATE, due_on DATE, paid_on DATE |
| Product | id, name, category, launched_on DATE, list_price_per_seat FLOAT |
| Feature | id, name, description, released_on DATE, status (ga, beta, planned), tags LIST<STRING> |

**Support**

| Label | Properties |
| --- | --- |
| Ticket | id, subject, priority (urgent, high, normal, low), status (open, pending, escalated, resolved, closed), channel (email, portal, chat, phone), opened_at, closed_at, resolution_minutes INT, first_response_minutes INT, csat INT (1-5, about 40% of closed tickets), tags LIST<STRING> |
| TicketComment | id, body, author_type (customer, agent), is_internal BOOL, created_at |

**Engineering and people**

| Label | Properties |
| --- | --- |
| Service | id, name, tier INT (0 foundations, 3 edge), language, lifecycle (production, deprecated, experimental), slo_target FLOAT, description |
| Repo | id, name, language, created_on DATE, archived BOOL, loc INT |
| Deployment | id, version, deployed_at, status (succeeded, failed, rolled_back), environment (production, staging), duration_s INT, commit_count INT |
| Incident | id, title, severity (SEV1..SEV4), started_at, resolved_at, status (resolved, monitoring, open), duration_minutes INT, postmortem_done BOOL, summary |
| Team | id, name, function (engineering, sre, support, customer-success, product, executive), created_on DATE |
| Employee | id, name, email, role, department, hired_on DATE, left_on DATE, active BOOL, on_call BOOL, office |
| Doc | id, title, kind (runbook, design-doc, howto, postmortem), updated_on DATE, url |

## Relationships

| Type | Direction | Meaning |
| --- | --- | --- |
| CONTACT_AT | Contact -> Customer | person works at the customer |
| HAS_SUBSCRIPTION | Customer -> Subscription | |
| FOR_PRODUCT | Subscription -> Product | |
| HAS_INVOICE | Subscription -> Invoice | |
| HAS_FEATURE | Product -> Feature | |
| ACCOUNT_MANAGER | Customer -> Employee | customer success manager (Enterprise, Mid-Market, some SMB) |
| OPENED | Customer -> Ticket | |
| REPORTED_BY | Ticket -> Contact | the customer's person who wrote in |
| ABOUT_PRODUCT / ABOUT_FEATURE | Ticket -> Product / Feature | |
| HANDLED_BY | Ticket -> Employee | assigned agent (absent for unassigned tickets) |
| HAS_COMMENT | Ticket -> TicketComment | |
| WRITTEN_BY | TicketComment -> Employee | agent or engineer; internal notes are by engineers |
| LINKED_TO_INCIDENT | Ticket -> Incident | ticket was caused by (or attributed to) the incident |
| MEMBER_OF | Employee -> Team | |
| REPORTS_TO | Employee -> Employee | manager chain, up to the CEO |
| OWNS | Team -> Service | |
| HAS_REPO | Service -> Repo | several services can share a repo |
| IMPLEMENTS | Service -> Feature | |
| DEPENDS_ON {kind: hard or soft} | Service -> Service | runtime dependency; always to a lower tier, so acyclic |
| ON_CALL_FOR {since DATE} | Employee -> Service | on-call rotation |
| OF_SERVICE | Deployment -> Service | |
| DEPLOYED_BY | Deployment -> Employee | |
| AFFECTS | Incident -> Service | the origin service plus some dependents |
| CAUSED_BY | Incident -> Deployment | absent when no deployment explains it |
| LED_BY | Incident -> Employee | incident lead |
| RESOLVED_USING | Incident -> Doc | runbook that was used |
| HAS_POSTMORTEM | Incident -> Doc | |
| DOCUMENTS | Doc -> Service | |
| AUTHORED_BY | Doc -> Employee | |

## Diagram

```mermaid
graph LR
  Contact -->|CONTACT_AT| Customer
  Customer -->|HAS_SUBSCRIPTION| Subscription
  Subscription -->|FOR_PRODUCT| Product
  Subscription -->|HAS_INVOICE| Invoice
  Product -->|HAS_FEATURE| Feature
  Customer -->|OPENED| Ticket
  Customer -->|ACCOUNT_MANAGER| Employee
  Ticket -->|ABOUT_FEATURE| Feature
  Ticket -->|ABOUT_PRODUCT| Product
  Ticket -->|HANDLED_BY| Employee
  Ticket -->|HAS_COMMENT| TicketComment
  Ticket -->|LINKED_TO_INCIDENT| Incident
  Service -->|IMPLEMENTS| Feature
  Service -->|DEPENDS_ON| Service
  Team -->|OWNS| Service
  Service -->|HAS_REPO| Repo
  Employee -->|MEMBER_OF| Team
  Employee -->|REPORTS_TO| Employee
  Employee -->|ON_CALL_FOR| Service
  Deployment -->|OF_SERVICE| Service
  Incident -->|AFFECTS| Service
  Incident -->|CAUSED_BY| Deployment
  Incident -->|HAS_POSTMORTEM| Doc
  Doc -->|DOCUMENTS| Service
```

Typical cross-area hops: Customer -> Ticket -> Feature <- Service <- Team (who owns the code behind
what this customer complained about); Customer -> Ticket -> Incident -> Deployment -> Employee (who
shipped the change that hurt this customer).
