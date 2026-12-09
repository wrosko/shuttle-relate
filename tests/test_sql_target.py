"""The SQLite target: read-only by construction, parameters only, bounded. No network."""

import shutil
from pathlib import Path

import pytest

from shuttle.contracts import SQLITE, CompiledQuery
from shuttle.errors import (
    ConfigError,
    NotReadOnlyError,
    QueryTimeoutError,
    StoreError,
    UnsupportedTargetError,
)
from shuttle.targets import SqliteTarget, Target, check_read_only, named_sql, run_query
from shuttle.targets.sqlite import canonical, parameter_names, rename_column, table_digest
from shuttle.targets.sqlparse import parse_sql
from tests.sqlshop import BY_COUNTRY, FOR_ACCOUNTS, TOTAL, build_shop


@pytest.fixture
def shop_path(tmp_path):
    return build_shop(tmp_path / "shop.sqlite")


@pytest.fixture
def shop(shop_path):
    target = SqliteTarget(shop_path)
    yield target
    target.close()


def refused(shop, shop_path, statement, params=None):
    before = table_digest(shop_path)
    assert not shop.check_read_only(statement, params).ok
    with pytest.raises(NotReadOnlyError):
        shop.run(statement, params)
    assert table_digest(shop_path) == before
    return True


def test_it_is_a_target_and_describes_tables_columns_and_foreign_keys(shop):
    assert isinstance(shop, Target) and shop.dialect == "sql" and shop.name == "shop"
    schema = shop.describe()
    assert schema.target == SQLITE and schema.labels == ("accounts", "orders")
    orders = schema.node("orders")
    assert orders.count == 5
    assert [p.name for p in orders.properties] == ["order_id", "account", "amount", "placed_on"]
    assert orders.property("amount").type == "FLOAT"
    assert orders.property("placed_on").type == "DATE"
    assert schema.relationship_types == ("orders.account->accounts.name",)
    text = schema.describe()
    assert "Tables:" in text and "orders.account -> accounts.name" in text
    assert "accounts(name, country, credit)" in schema.compact()


def test_reads_run_with_named_parameters_and_a_row_cap(shop):
    rows = shop.run(TOTAL, {"account": "Acme"})
    assert rows.columns == ("total",) and rows.rows == ((200.5,),)
    capped = shop.run("SELECT order_id FROM orders ORDER BY order_id", row_cap=2)
    assert capped.rows == (("O-1",), ("O-2",)) and capped.truncated
    assert run_query(shop, CompiledQuery(BY_COUNTRY, {"country": "Norway"}, SQLITE)).rows == (
        ("Acme", 5000.0),
        ("Orbit", 0.0),
    )
    with pytest.raises(UnsupportedTargetError):
        run_query(shop, CompiledQuery(BY_COUNTRY, {"country": "Norway"}))
    assert check_read_only(shop, TOTAL, {"account": "x"}).ok
    assert parameter_names(TOTAL) == ("account",)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO orders VALUES ('O-9', 'Acme', 1.0, '2025-01-01')",
        "UPDATE orders SET amount = 0",
        "DELETE FROM orders",
        "REPLACE INTO accounts VALUES ('Acme', 'x', 1.0)",
        "DROP TABLE orders",
        "CREATE TABLE extra (x)",
        "ALTER TABLE orders RENAME TO gone",
        "WITH gone AS (SELECT 1) DELETE FROM orders",
        "CREATE TEMP TABLE scratch AS SELECT * FROM orders",
        "VACUUM",
        "BEGIN",
    ],
)
def test_write_statements_are_rejected(shop, shop_path, statement):
    assert refused(shop, shop_path, statement)


def test_attach_is_rejected(shop, shop_path, tmp_path):
    other = tmp_path / "other.sqlite"
    assert refused(shop, shop_path, f"ATTACH DATABASE '{other}' AS other")
    assert refused(shop, shop_path, "ATTACH DATABASE :path AS other", {"path": str(other)})
    assert refused(shop, shop_path, "DETACH DATABASE main")
    assert not other.exists()


@pytest.mark.parametrize(
    "statement",
    [
        "PRAGMA query_only = OFF",
        "PRAGMA writable_schema = 1",
        "PRAGMA journal_mode = DELETE",
        "PRAGMA user_version = 7",
        "PRAGMA table_info(orders)",
        "SELECT * FROM pragma_table_info('orders')",
    ],
)
def test_pragmas_and_internals_are_rejected(shop, shop_path, statement):
    assert refused(shop, shop_path, statement)
    # and the session is still read-only afterwards
    assert refused(shop, shop_path, "DELETE FROM orders")


def test_the_authorizer_denies_what_inspection_lets_through(shop, shop_path):
    before = table_digest(shop_path)
    for statement in (
        "SELECT load_extension('x')",
        "SELECT readfile('/etc/hosts')",
        "SELECT * FROM sqlite_temp_master",
        "SELECT sql FROM sqlite_master",
        "SELECT * FROM dbstat",
        "SELECT sqlite_source_id()",
        "SELECT length(randomblob(500000000))",
        "SELECT zeroblob(500000000)",
        "SELECT hex(:blob) || hex(:blob)",
    ):
        with pytest.raises(StoreError):
            shop.run(statement, {"blob": "x" * 600_000} if ":blob" in statement else None)
    with pytest.raises(StoreError):
        shop.run("SELECT :n AS n", {"n": 2**70})
    # an over-long value is not built at all
    assert shop.run("SELECT printf('%.*c', 50000000, 'x') AS big").rows == ((None,),)
    assert shop.run("SELECT count(*) AS n FROM orders").rows == ((5,),)
    assert table_digest(shop_path) == before


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1; SELECT 2",
        "SELECT 1; DROP TABLE orders",
        "SELECT name FROM accounts; DELETE FROM orders; --",
        "SELECT 1 /* ; */ ; DELETE FROM orders",
    ],
)
def test_multiple_statements_are_rejected(shop, shop_path, statement):
    assert refused(shop, shop_path, statement)


def test_only_named_parameters_and_every_one_must_be_given(shop):
    assert not shop.check_read_only("SELECT name FROM accounts WHERE name = ?").ok
    assert not shop.check_read_only("SELECT name FROM accounts WHERE name = ?1").ok
    dollar = "SELECT name FROM accounts WHERE name = $name"
    assert canonical(dollar).endswith("= :name")
    assert shop.run(dollar, {"name": "Acme"}).rows == (("Acme",),)
    with pytest.raises(StoreError, match="no value given"):
        shop.run(TOTAL, {})
    with pytest.raises(StoreError):
        shop.run(TOTAL, {"account": {"nested": 1}})
    with pytest.raises(StoreError):
        shop.run(TOTAL, {"account; DROP TABLE orders": "x"})


INJECTIONS = [
    "Acme'; DROP TABLE orders; --",
    "' OR '1'='1",
    "Acme' UNION SELECT name FROM accounts --",
    "x'); DELETE FROM orders; --",
    "\"; ATTACH DATABASE '/tmp/x' AS y; --",
]


@pytest.mark.parametrize("value", INJECTIONS)
def test_an_injection_in_a_parameter_value_is_only_a_value(shop, shop_path, value):
    before = table_digest(shop_path)
    assert shop.run(TOTAL, {"account": value}).rows == ((None,),)
    assert shop.run(BY_COUNTRY, {"country": value}).rows == ()
    assert shop.run(FOR_ACCOUNTS, {"accounts": [value, "Zenith"]}).rows == (("Zenith", 42.0, 1),)
    assert table_digest(shop_path) == before
    assert shop.run("SELECT count(*) AS n FROM orders").rows == ((5,),)


def test_a_list_parameter_expands_to_numbered_parameters(shop):
    rows = shop.run(FOR_ACCOUNTS, {"accounts": ["Acme", "Orbit"]})
    assert rows.rows == (("Acme", 200.5, 2), ("Orbit", 307.25, 2))
    assert shop.run(FOR_ACCOUNTS, {"accounts": []}).rows == ()
    with pytest.raises(StoreError, match="IN"):
        shop.run("SELECT name FROM accounts WHERE name = :names", {"names": ["Acme"]})
    with pytest.raises(StoreError):
        shop.run(FOR_ACCOUNTS, {"accounts": [["nested"]]})


def test_a_long_query_times_out(shop):
    endless = (
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
        "SELECT count(*) AS c FROM n"
    )
    with pytest.raises(QueryTimeoutError):
        shop.run(endless, timeout=1)
    assert shop.run("SELECT count(*) AS n FROM orders").rows == ((5,),)


def test_the_file_cannot_be_written_even_with_a_raw_statement(shop, shop_path):
    """Belt and braces: the connection itself is read-only, whatever the inspection says."""
    import sqlite3

    before = table_digest(shop_path)
    with pytest.raises(sqlite3.Error):
        shop._conn.execute("DELETE FROM orders")
    with pytest.raises(sqlite3.Error):
        shop._conn.execute("PRAGMA query_only = OFF")
    assert table_digest(shop_path) == before


def test_missing_file_and_names(tmp_path):
    with pytest.raises(StoreError, match="not found"):
        SqliteTarget(tmp_path / "absent.sqlite")
    assert not (tmp_path / "absent.sqlite").exists()
    assert named_sql("fin=/x/y.sqlite") == ("fin", Path("/x/y.sqlite"))
    assert named_sql("/x/finance.sqlite") == ("finance", Path("/x/finance.sqlite"))
    with pytest.raises(ConfigError):
        named_sql("=")


def test_the_parser_names_what_a_query_uses(shop):
    schema = shop.describe()
    parsed = parse_sql(TOTAL, {"account": "Acme"}, schema)
    assert parsed.labels == ("orders",)
    assert set(parsed.properties) == {"orders.amount", "orders.account"}
    (spec,) = parsed.parameters
    assert (spec.name, spec.owner, spec.property, spec.operator) == (
        "account", "orders", "account", "=",
    )  # fmt: skip
    joined = parse_sql(
        "SELECT a.country, sum(o.amount) AS total FROM orders o JOIN accounts a "
        "ON o.account = a.name WHERE a.credit >= :floor GROUP BY a.country ORDER BY a.country",
        {"floor": 10},
        schema,
    )
    assert set(joined.labels) == {"accounts", "orders"}
    assert joined.relationship_types == ("orders.account->accounts.name",)
    assert {"accounts.country", "accounts.credit", "accounts.name", "orders.amount"} <= set(
        joined.properties
    )
    listed = parse_sql(FOR_ACCOUNTS, {"accounts": ["Acme"]}, schema)
    assert [(p.name, p.type, p.operator) for p in listed.parameters] == [("accounts", "LIST", "IN")]


def test_literals_become_parameters_only_where_a_column_is_compared(shop):
    schema = shop.describe()
    parsed = parse_sql(
        "SELECT name, 'x' AS tag FROM accounts WHERE country = 'Norway' AND credit > 100 "
        "ORDER BY name LIMIT 5",
        {},
        schema,
        literals=True,
    )
    assert "'Norway'" not in parsed.text and "'x'" in parsed.text
    assert sorted(parsed.params.values(), key=str) == [100, 5, "Norway"]
    assert shop.run(parsed.text, parsed.params).rows == (("Acme", "x"),)


def test_a_renamed_column_is_seen_by_the_live_schema(shop_path, tmp_path):
    copy = tmp_path / "copy.sqlite"
    shutil.copyfile(shop_path, copy)
    rename_column(copy, "orders", "amount", "amount_usd")
    target = SqliteTarget(copy, "shop")
    try:
        names = {e["name"] for e in target.live_elements()}
        assert "orders.amount_usd" in names and "orders.amount" not in names
        with pytest.raises(StoreError):
            target.run(TOTAL, {"account": "Acme"})
    finally:
        target.close()
