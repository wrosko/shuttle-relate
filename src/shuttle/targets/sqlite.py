"""The SQLite target. The only module where SQL text is written or run.

A SQLite file is questioned strictly read-only, in four independent layers:

    file        opened through a URI with `mode=ro`
    connection  `PRAGMA query_only=ON`, no attached databases allowed, no extension loading
    authorizer  a callback SQLite consults while compiling every statement: only SELECT,
                column reads of the main database, recursion and ordinary functions pass;
                writes, ATTACH/DETACH, PRAGMA, transactions and everything else are denied
    inspection  before anything is compiled, the statement text is read: one statement only,
                it must start with SELECT or WITH, it names no write, schema, ATTACH or PRAGMA
                keyword, and it uses named parameters only

Values are always bound parameters. A list parameter is allowed only as `IN (:name)` and is
expanded to numbered named parameters (`:name__0, :name__1, ...`), never spliced into the text.
Table and column names cannot be parameters in SQL: the few fixed statements that need one
(schema reading, value lookup) take the name from the store's own catalogue, accept plain
identifiers only and quote them.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shuttle.contracts import (
    SQLITE,
    NodeType,
    PropertyInfo,
    QueryRows,
    QueryTarget,
    ReadOnlyCheck,
    RelationshipType,
    SchemaSummary,
)
from shuttle.errors import NotReadOnlyError, QueryTimeoutError, StoreError

LOW_CARDINALITY = 12  # a column with at most this many distinct values lists them all
EXAMPLES = 3
MAX_VALUE_CHARS = 80
SCAN = 2000  # rows read per column when sampling values for drift
KEEP = 20  # distinct sampled values kept per column
VALUE_SCAN = 2000  # distinct values read when grounding a question's value
MAX_LIST = 1000  # items in one list parameter
RANGE_TYPES = {"INTEGER", "FLOAT", "DATE", "LOCAL DATETIME"}
LABEL, RELATIONSHIP, PROPERTY = "label", "relationship", "property"  # memory-graph kinds

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PARAM_PREFIXES = ":$@"
_WRITES = frozenset(
    "INSERT UPDATE DELETE REPLACE UPSERT MERGE TRUNCATE INTO".split()  # noqa: SIM905
)
_SCHEMA = frozenset(
    "CREATE DROP ALTER ATTACH DETACH PRAGMA VACUUM REINDEX ANALYZE".split()  # noqa: SIM905
)
_TRANSACTION = frozenset("BEGIN COMMIT ROLLBACK SAVEPOINT RELEASE".split())  # noqa: SIM905
_DENIED_FUNCTIONS = frozenset(
    {
        "load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "zipfile", "sqlar",
        "randomblob", "zeroblob", "sqlite_compileoption_get", "sqlite_compileoption_used",
        "sqlite_source_id",
    }
)  # fmt: skip
MAX_VALUE_BYTES = 1_000_000  # no single value (string or blob) may be larger than this
_ALLOWED_ACTIONS = frozenset({sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE})

_TABLES = "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
_COLUMNS = "SELECT name, type, pk FROM pragma_table_info(?) ORDER BY cid"
_FOREIGN_KEYS = (
    'SELECT "from" AS column, "table" AS ref_table, "to" AS ref_column '
    "FROM pragma_foreign_key_list(?) ORDER BY id, seq"
)
_PRIMARY_KEY = "SELECT name FROM pragma_table_info(?) WHERE pk > 0 ORDER BY pk"
_SETUP = (
    "PRAGMA query_only = ON",
    "PRAGMA trusted_schema = OFF",
    "PRAGMA temp_store = MEMORY",
    "PRAGMA hard_heap_limit = 268435456",
)
_EMPTY_LIST = "(SELECT NULL WHERE 0)"


# --------------------------------------------------------------------------- statement text


@dataclass(frozen=True)
class Token:
    kind: str  # word | string | quoted | param | positional | number | semicolon | other
    text: str
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    """A SQL statement as tokens, with comments dropped. String literals and quoted identifiers
    are single tokens, so nothing inside them is read as a keyword or a parameter. An
    unterminated string, quoted identifier or comment raises ValueError."""
    out: list[Token] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif text.startswith("--", i):
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated comment")
            i = end + 2
        elif ch in "'\"`":
            j = i + 1
            while True:
                j = text.find(ch, j)
                if j < 0:
                    raise ValueError("unterminated string or quoted name")
                if text.startswith(ch, j + 1):  # a doubled quote is an escaped quote
                    j += 2
                    continue
                break
            out.append(Token("string" if ch == "'" else "quoted", text[i : j + 1], i, j + 1))
            i = j + 1
        elif ch == "[":
            j = text.find("]", i)
            if j < 0:
                raise ValueError("unterminated quoted name")
            out.append(Token("quoted", text[i : j + 1], i, j + 1))
            i = j + 1
        elif ch in _PARAM_PREFIXES and i + 1 < n and (text[i + 1].isalpha() or text[i + 1] == "_"):
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(Token("param", text[i:j], i, j))
            i = j
        elif ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            j = i
            while j < n and (text[j].isdigit() or text[j] == "."):
                j += 1
            if (
                j < n
                and text[j] in "eE"
                and j + 1 < n
                and (text[j + 1].isdigit() or text[j + 1] in "+-")
            ):
                j += 2
                while j < n and text[j].isdigit():
                    j += 1
            out.append(Token("number", text[i:j], i, j))
            i = j
        elif ch == "?":
            j = i + 1
            while j < n and text[j].isdigit():
                j += 1
            out.append(Token("positional", text[i:j], i, j))
            i = j
        elif ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            out.append(Token("word", text[i:j], i, j))
            i = j
        elif ch == ";":
            out.append(Token("semicolon", ch, i, i + 1))
            i += 1
        else:
            out.append(Token("other", ch, i, i + 1))
            i += 1
    return out


def inspect(text: str) -> ReadOnlyCheck:
    """Read a statement without compiling it. Passes only one SELECT (or WITH ... SELECT)
    statement that names no write, schema-change, ATTACH, PRAGMA or transaction keyword and
    uses named parameters only. When unsure it fails: a column that happens to be called
    `update` must be quoted."""
    try:
        found = tokens(text)
    except ValueError as exc:
        return ReadOnlyCheck(False, "", f"the statement does not parse: {exc}")
    while found and found[-1].kind == "semicolon":
        found.pop()
    if not found:
        return ReadOnlyCheck(False, "", "the statement is empty")
    if any(t.kind == "semicolon" for t in found):
        return ReadOnlyCheck(False, "", "more than one statement; only one SELECT may run")
    words = [(i, t.text.upper()) for i, t in enumerate(found) if t.kind == "word"]
    first = found[0].text.upper() if found[0].kind == "word" else ""
    for i, word in words:
        called = i + 1 < len(found) and found[i + 1].text == "("
        if word == "REPLACE" and called:  # the replace() string function
            continue
        if word in _WRITES:
            return ReadOnlyCheck(False, "w", f"query writes data ({word})")
        if word in _SCHEMA or word.startswith("PRAGMA_"):
            return ReadOnlyCheck(False, "s", f"query changes or inspects the database ({word})")
        if word in _TRANSACTION:
            return ReadOnlyCheck(False, "w", f"query controls a transaction ({word})")
    if first not in ("SELECT", "WITH"):
        return ReadOnlyCheck(False, "", "only a SELECT statement may run")
    if any(t.kind == "positional" for t in found):
        return ReadOnlyCheck(False, "", "positional parameters (?) are not accepted; use :name")
    return ReadOnlyCheck(True, "r")


def parameter_names(text: str) -> tuple[str, ...]:
    """Named parameters of a statement, in order of first use, without their prefix."""
    try:
        return tuple(dict.fromkeys(t.text[1:] for t in tokens(text) if t.kind == "param"))
    except ValueError:
        return ()


def canonical(text: str) -> str:
    """The statement with every named parameter written `:name` (SQLite also accepts `$name`
    and `@name`); text inside strings and quoted names is left alone."""
    try:
        found = [t for t in tokens(text) if t.kind == "param" and t.text[0] != ":"]
    except ValueError:
        return text
    for token in reversed(found):
        text = f"{text[: token.start]}:{token.text[1:]}{text[token.end :]}"
    return text


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, bool | int | float | str)


def bind(text: str, params: Mapping[str, Any] | None) -> tuple[str, dict[str, Any]]:
    """The statement and the values to bind to it.

    Every named parameter in the text must have a value; values the text does not name are
    dropped. A scalar is bound as it is. A list is accepted only where the text says
    `IN (:name)` or `IN :name`; that place becomes `IN (:name__0, :name__1, ...)` and each
    item is bound to its own parameter. Nothing from a value ever enters the statement text.
    Raises StoreError for anything else.
    """
    given = dict(params or {})
    for name, value in given.items():
        if not IDENTIFIER.match(str(name)):
            raise StoreError(f"not a parameter name: {str(name)[:40]!r}")
        items = value if isinstance(value, list | tuple) else [value]
        if not all(_scalar(item) for item in items):
            raise StoreError(f"parameter {name} holds a value that cannot be bound")
        if isinstance(value, list | tuple) and len(value) > MAX_LIST:
            raise StoreError(f"list parameter {name} has more than {MAX_LIST} items")
    try:
        found = tokens(text)
    except ValueError as exc:
        raise StoreError(f"the statement does not parse: {exc}") from None
    bound: dict[str, Any] = {}
    edits: list[tuple[int, int, str]] = []
    for index, token in enumerate(found):
        if token.kind != "param":
            continue
        name = token.text[1:]
        if name not in given:
            raise StoreError(f"no value given for parameter :{name}")
        value = given[name]
        if not isinstance(value, list | tuple):
            bound[name] = value
            continue
        before = found[index - 1] if index else None
        after = found[index + 1] if index + 1 < len(found) else None
        wrapped = (
            before is not None and before.text == "(" and after is not None and after.text == ")"
        )
        keyword = found[index - 2] if wrapped and index >= 2 else before
        if keyword is None or keyword.kind != "word" or keyword.text.upper() != "IN":
            raise StoreError(f"list parameter :{name} may only be used as IN (:{name})")
        names = [f"{name}__{k}" for k in range(len(value))]
        if any(other in given for other in names):
            raise StoreError(f"parameter names clash with the items of list parameter :{name}")
        bound.update(zip(names, value, strict=True))
        inner = ", ".join(f":{item}" for item in names)
        start, end = (before.start, after.end) if wrapped else (token.start, token.end)
        edits.append((start, end, f"({inner})" if names else _EMPTY_LIST))
    for start, end, replacement in reversed(edits):
        text = text[:start] + replacement + text[end:]
    return text, bound


# --------------------------------------------------------------------------- the target


def _authorize(action: int, arg1: Any, arg2: Any, database: Any, _source: Any) -> int:
    if action in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        internal = str(arg1 or "").lower().startswith("sqlite_") or str(arg1 or "") == "dbstat"
        allowed = database in (None, "main") and not internal
        return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION:
        denied = str(arg2 or "").lower() in _DENIED_FUNCTIONS
        return sqlite3.SQLITE_DENY if denied else sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _quote(name: str) -> str:
    """A catalogue name as a quoted identifier. Only plain identifiers are accepted."""
    if not IDENTIFIER.match(name):
        raise StoreError(f"not a plain table or column name: {name[:40]!r}")
    return f'"{name}"'


def _open(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise StoreError(f"SQLite file not found: {path}")
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
        for statement in _SETUP:
            conn.execute(statement)
        conn.execute(_TABLES).fetchone()  # fails here when the file is not a database
    except sqlite3.Error as exc:
        raise StoreError(f"could not open SQLite file {path.name}: {exc}") from None
    return conn


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value) if not isinstance(value, bytes) else f"<{len(value)} bytes>"


def column_type(declared: str) -> str:
    """A declared column type as one of shuttle's schema type names."""
    name = (declared or "").upper()
    if "DATETIME" in name or "TIMESTAMP" in name:
        return "LOCAL DATETIME"
    if "DATE" in name:
        return "DATE"
    if "BOOL" in name:
        return "BOOLEAN"
    if "INT" in name:
        return "INTEGER"
    if any(part in name for part in ("REAL", "FLOA", "DOUB", "NUMERIC", "DECIMAL")):
        return "FLOAT"
    return "STRING"


class SqliteTarget:
    """One SQLite file, read-only. `name` defaults to the file's stem."""

    target: QueryTarget = SQLITE

    def __init__(self, path: str | Path, name: str | None = None):
        self.path = Path(str(path))
        self.name = name if name is not None else self.path.stem
        self._conn = _open(self.path)
        if hasattr(self._conn, "setlimit"):
            self._conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            self._conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        self._conn.set_authorizer(_authorize)
        self._schema: SchemaSummary | None = None

    @property
    def dialect(self) -> str:
        return self.target.dialect

    def close(self) -> None:
        self._conn.close()

    # ----------------------------------------------------------------------- queries

    def check_read_only(self, query: str, params: Mapping[str, Any] | None = None) -> ReadOnlyCheck:
        return inspect(query)

    def run(
        self, query: str, params: Mapping[str, Any] | None = None, *, timeout: int = 10,
        row_cap: int = 200,
    ) -> QueryRows:  # fmt: skip
        """Run one SELECT. Raises NotReadOnlyError before anything is compiled if the text
        does not pass `inspect`, and again if SQLite's authorizer denies any part of it;
        QueryTimeoutError past `timeout` seconds; StoreError for other failures."""
        check = inspect(query)
        if not check.ok:
            raise NotReadOnlyError(f"refusing to run: {check.error}")
        text, bound = bind(query, params)
        started = time.perf_counter()
        deadline = started + max(timeout, 0)
        self._conn.set_progress_handler(lambda: int(time.perf_counter() > deadline), 5000)
        cursor = self._conn.cursor()
        try:
            cursor.execute(text, bound)
            if cursor.description is None:
                raise StoreError("query failed: the statement returns no columns")
            columns = tuple(d[0] for d in cursor.description)
            fetched = cursor.fetchmany(row_cap + 1)
        except (sqlite3.Error, OverflowError) as exc:
            message = str(exc)
            if "interrupted" in message:
                raise QueryTimeoutError(
                    f"query exceeded the {timeout}s statement timeout"
                ) from None
            if "not authorized" in message or "readonly" in message or "prohibited" in message:
                raise NotReadOnlyError(f"refusing to run: SQLite denied it ({message})") from None
            raise StoreError(f"query failed: {message}") from None
        finally:
            cursor.close()
            self._conn.set_progress_handler(None, 0)
        rows = tuple(tuple(_plain(v) for v in row) for row in fetched[:row_cap])
        return QueryRows(columns, rows, len(fetched) > row_cap, time.perf_counter() - started)

    def values(
        self, owner: str, property: str, question: str, terms: tuple[str, ...] = (), *,
        limit: int = 8, kind: str = "node",
    ) -> tuple[Any, ...]:  # fmt: skip
        """Stored values of `owner.property` the question may mean: values the question states
        as whole words first (longest first), then values containing one of `terms`."""
        table = self.schema.node(owner)
        if table is None or table.property(property) is None:
            raise StoreError(f"no column {owner}.{property} in {self.name}")
        column = _quote(property)
        statement = (
            f"SELECT DISTINCT {column} AS v FROM {_quote(owner)} "
            f"WHERE {column} IS NOT NULL LIMIT :cap"
        )
        stored = [
            row[0] for row in self.run(statement, {"cap": VALUE_SCAN}, row_cap=VALUE_SCAN).rows
        ]
        text = question.lower()
        lowered = tuple(dict.fromkeys(t.lower() for t in terms if len(t) >= 3))
        exact = [
            v for v in stored if not isinstance(v, bool) and _whole_words(str(v).lower(), text)
        ]
        exact.sort(key=lambda v: (-len(str(v)), str(v)))
        partial = [v for v in stored if any(t in str(v).lower() for t in lowered)]
        partial.sort(
            key=lambda v: (-sum(t in str(v).lower() for t in lowered), len(str(v)), str(v))
        )
        out: list[Any] = []
        for value in exact + partial:
            if value not in out:
                out.append(value)
        return tuple(out[:limit])

    def sample(self, table: str, limit: int = 2000) -> list[dict[str, Any]]:
        """Up to `limit` rows of one table as column -> value maps (for profiling what its
        columns hold). The table must be one the schema lists."""
        if self.schema.node(table) is None:
            raise StoreError(f"no table {table!r} in {self.name}")
        rows = self.run(f"SELECT * FROM {_quote(table)} LIMIT :n", {"n": limit}, row_cap=limit)
        return [dict(zip(rows.columns, row, strict=True)) for row in rows.rows]

    # ----------------------------------------------------------------------- schema

    @property
    def schema(self) -> SchemaSummary:
        if self._schema is None:
            self._schema = self.describe()
        return self._schema

    def describe(self) -> SchemaSummary:
        """Tables as node types, columns as their properties (with value profiles) and foreign
        keys as relationship types named "table.column->table.column". Tables or columns whose
        names are not plain identifiers are left out."""
        catalogue = self._catalogue()
        nodes = []
        relationships = []
        for table, (columns, foreign_keys, _) in catalogue.items():
            quoted = _quote(table)
            count = self.run(f"SELECT count(*) AS n FROM {quoted}").rows[0][0]
            properties = tuple(
                self._profile(table, name, column_type(declared)) for name, declared in columns
            )
            nodes.append(NodeType(table, count, properties))
            for column, ref_table, ref_column in foreign_keys:
                if ref_table in catalogue:
                    relationships.append(
                        RelationshipType(
                            f"{table}.{column}->{ref_table}.{ref_column}",
                            endpoints=((table, ref_table),),
                        )
                    )
        schema = SchemaSummary(self.name, tuple(nodes), tuple(relationships), SQLITE)
        self._schema = schema
        return schema

    def _catalogue(
        self,
    ) -> dict[str, tuple[list[tuple[str, str]], list[tuple[str, str, str]], list[str]]]:
        """table -> (columns with declared types, foreign keys, primary key columns), read on a
        connection of its own: the catalogue statements are fixed text, and the connection
        that runs queries never allows them."""
        conn = _open(self.path)
        out = {}
        try:
            tables = [r[0] for r in conn.execute(_TABLES) if IDENTIFIER.match(r[0])]
            for table in tables:
                if table.lower().startswith("sqlite_"):
                    continue
                columns = [
                    (r[0], r[1]) for r in conn.execute(_COLUMNS, (table,)) if IDENTIFIER.match(r[0])
                ]
                foreign_keys = []
                primary = [r[0] for r in conn.execute(_PRIMARY_KEY, (table,))]
                for column, ref_table, ref_column in conn.execute(_FOREIGN_KEYS, (table,)):
                    if ref_column is None:  # REFERENCES t: the referenced table's primary key
                        keys = [r[0] for r in conn.execute(_PRIMARY_KEY, (ref_table,))]
                        ref_column = keys[0] if len(keys) == 1 else None
                    if ref_column is not None and all(
                        IDENTIFIER.match(str(x)) for x in (column, ref_table, ref_column)
                    ):
                        foreign_keys.append((column, ref_table, ref_column))
                out[table] = (columns, foreign_keys, primary)
        except sqlite3.Error as exc:
            raise StoreError(f"could not read the schema of {self.path.name}: {exc}") from None
        finally:
            conn.close()
        return out

    def _profile(self, table: str, column: str, type_name: str) -> PropertyInfo:
        t, c = _quote(table), _quote(column)
        head = self.run(
            f"SELECT count(DISTINCT {c}) AS n, min({c}) AS lo, max({c}) AS hi, "
            f"max(length(CAST({c} AS TEXT))) AS longest FROM {t} WHERE {c} IS NOT NULL"
        ).rows[0]
        distinct, low, high, longest = head
        if not distinct:
            return PropertyInfo(column, type_name)
        minimum, maximum = (low, high) if type_name in RANGE_TYPES else (None, None)
        top = self.run(
            f"SELECT {c} AS v, count(*) AS n FROM {t} WHERE {c} IS NOT NULL "
            f"GROUP BY {c} ORDER BY n DESC, v LIMIT :k",
            {"k": LOW_CARDINALITY + 1},
        ).rows
        if type_name == "STRING" and (longest or 0) > MAX_VALUE_CHARS:
            return PropertyInfo(column, type_name, (str(top[0][0])[:MAX_VALUE_CHARS],))
        if distinct <= LOW_CARDINALITY:
            ordered = tuple(sorted((v for v, _ in top), key=lambda v: (str(type(v)), v)))
            return PropertyInfo(column, type_name, ordered, True, minimum, maximum)
        examples = tuple(v for v, _ in top[:EXAMPLES])
        return PropertyInfo(column, type_name, examples, False, minimum, maximum)

    def live_elements(self) -> list[dict[str, Any]]:
        """The schema as memory-graph element records (tables, then foreign keys, then
        columns), in the shape `shuttle.graph.drift` snapshots: tables are kind "label",
        foreign keys "relationship", columns "property" named "table.column" with sampled
        values. Keys are `<target name>|<kind>|<name>`."""
        schema = self.describe()
        out: list[dict[str, Any]] = []

        def key(kind: str, name: str) -> str:
            return f"{self.name}|{kind}|{name}"

        for node in schema.nodes:
            out.append({"key": key(LABEL, node.label), "kind": LABEL, "name": node.label,
                        "type": "", "values": [], "description": f"table {node.label}",
                        "owner_key": None, "owner": None})  # fmt: skip
        for rel in schema.relationships:
            out.append({"key": key(RELATIONSHIP, rel.type), "kind": RELATIONSHIP,
                        "name": rel.type, "type": "", "values": [],
                        "description": f"foreign key {rel.type.replace('->', ' -> ')}",
                        "owner_key": None, "owner": None})  # fmt: skip
        for node in schema.nodes:
            t = _quote(node.label)
            for prop in node.properties:
                c = _quote(prop.name)
                sampled = self.run(
                    f"SELECT DISTINCT CAST(v AS TEXT) AS v FROM (SELECT {c} AS v FROM {t} "
                    f"WHERE {c} IS NOT NULL LIMIT :scan) LIMIT :keep",
                    {"scan": SCAN, "keep": KEEP},
                ).rows
                values = [r[0] for r in sampled if len(r[0]) <= MAX_VALUE_CHARS]
                example = f", e.g. {', '.join(values[:3])}" if values else ""
                name = f"{node.label}.{prop.name}"
                out.append({"key": key(PROPERTY, name), "kind": PROPERTY, "name": name,
                            "type": prop.type, "values": values,
                            "description": f"column {prop.name} ({prop.type}) of table "
                                           f"{node.label}{example}",
                            "owner_key": key(LABEL, node.label), "owner": node.label})  # fmt: skip
        return out

    def references(self) -> list[dict[str, str]]:
        """Foreign keys as records: the relationship element's name, the two tables and the
        two columns (all "table.column" names as stored in the memory graph)."""
        out = []
        for rel in self.schema.relationships:
            source, _, referenced = rel.type.partition("->")
            out.append({"name": rel.type, "from_table": source.split(".")[0],
                        "to_table": referenced.split(".")[0], "from_column": source,
                        "to_column": referenced})  # fmt: skip
        return out


def _whole_words(value: str, text: str) -> bool:
    if len(value) < 2:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text) is not None


# --------------------------------------------------------------------------- writing (demo, tests)

_TYPES = frozenset({"TEXT", "INTEGER", "REAL", "DATE", "DATETIME", "BOOLEAN", "NUMERIC"})


@dataclass(frozen=True)
class TableSpec:
    """A table to create: `columns` are (name, type) pairs with a type from a fixed list;
    `foreign_keys` are (column, referenced table, referenced column)."""

    name: str
    columns: tuple[tuple[str, str], ...]
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[tuple[str, str, str], ...] = ()


def create_database(
    path: str | Path, tables: Sequence[TableSpec], rows: Mapping[str, Sequence[Sequence[Any]]]
) -> None:
    """Create a new SQLite file with these tables and rows (the demo generator and tests use
    it; nothing in the question-answering path writes). Names must be plain identifiers; rows
    are bound values."""
    path = Path(str(path))
    if path.exists():
        raise StoreError(f"{path} exists")
    conn = sqlite3.connect(str(path))
    try:
        for table in tables:
            parts = []
            for name, type_name in table.columns:
                if type_name not in _TYPES:
                    raise StoreError(f"unknown column type {type_name!r}")
                parts.append(f"{_quote(name)} {type_name}")
            if table.primary_key:
                parts.append(f"PRIMARY KEY ({', '.join(_quote(c) for c in table.primary_key)})")
            for column, ref_table, ref_column in table.foreign_keys:
                parts.append(
                    f"FOREIGN KEY ({_quote(column)}) REFERENCES "
                    f"{_quote(ref_table)} ({_quote(ref_column)})"
                )
            conn.execute(f"CREATE TABLE {_quote(table.name)} ({', '.join(parts)})")
            marks = ", ".join("?" for _ in table.columns)
            conn.executemany(
                f"INSERT INTO {_quote(table.name)} VALUES ({marks})", rows.get(table.name, ())
            )
        conn.commit()
        conn.execute("VACUUM")
    except sqlite3.Error as exc:
        raise StoreError(f"could not create {path.name}: {exc}") from None
    finally:
        conn.close()


def rename_column(path: str | Path, table: str, old: str, new: str) -> None:
    """Rename one column in a SQLite file (the demo's schema change; run it on a copy)."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(f"ALTER TABLE {_quote(table)} RENAME COLUMN {_quote(old)} TO {_quote(new)}")
        conn.commit()
    except sqlite3.Error as exc:
        raise StoreError(f"could not rename {table}.{old}: {exc}") from None
    finally:
        conn.close()


def table_digest(path: str | Path) -> dict[str, dict[str, Any]]:
    """Per table: row count and a hash of its rows in primary-key order (to verify a generated
    file against a committed manifest)."""
    import hashlib
    import json

    target = SqliteTarget(path)
    out: dict[str, dict[str, Any]] = {}
    try:
        for table, (columns, _, primary) in target._catalogue().items():
            order = ", ".join(_quote(c) for c in (primary or [name for name, _ in columns]))
            digest = hashlib.sha256()
            count = 0
            cursor = target._conn.execute(f"SELECT * FROM {_quote(table)} ORDER BY {order}")
            for row in cursor:
                digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode())
                count += 1
            out[table] = {"rows": count, "sha256": digest.hexdigest()}
    finally:
        target.close()
    return out
