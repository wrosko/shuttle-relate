"""A small SQLite store for tests: accounts named like the customers of the `support` graph
fixture, and their orders. Built in tmp_path through the library's own writer."""

from shuttle.targets.sqlite import TableSpec, create_database

TABLES = (
    TableSpec(
        "accounts",
        (("name", "TEXT"), ("country", "TEXT"), ("credit", "REAL")),
        ("name",),
    ),
    TableSpec(
        "orders",
        (("order_id", "TEXT"), ("account", "TEXT"), ("amount", "REAL"), ("placed_on", "DATE")),
        ("order_id",),
        (("account", "accounts", "name"),),
    ),
)
ROWS = {
    "accounts": [("Acme", "Norway", 5000.0), ("Zenith", "Chile", 1200.0), ("Orbit", "Norway", 0.0)],
    "orders": [
        ("O-1", "Acme", 120.5, "2025-01-10"),
        ("O-2", "Acme", 80.0, "2025-02-11"),
        ("O-3", "Zenith", 42.0, "2025-02-12"),
        ("O-4", "Orbit", 300.0, "2025-03-01"),
        ("O-5", "Orbit", 7.25, "2025-03-02"),
    ],
}
TOTAL = "SELECT round(sum(amount), 2) AS total FROM orders WHERE account = :account"
BY_COUNTRY = "SELECT name, credit FROM accounts WHERE country = :country ORDER BY name"
FOR_ACCOUNTS = (
    "SELECT account, round(sum(amount), 2) AS total, count(*) AS orders FROM orders "
    "WHERE account IN (:accounts) GROUP BY account ORDER BY account"
)


def build_shop(path):
    create_database(path, TABLES, ROWS)
    return path
