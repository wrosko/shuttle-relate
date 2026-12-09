import pytest
import relate

from shuttle.contracts import RELATE, CompiledQuery, QueryTarget
from shuttle.errors import NotReadOnlyError, QueryTimeoutError, StoreError, UnsupportedTargetError
from shuttle.graph import check_read_only, connect, read_schema, run_query

from .conftest import LONG_MESSAGE

# ----------------------------------------------------------------------------- opening


def test_connect_validates_the_path(tmp_path, movies_path):
    with pytest.raises(StoreError, match="must end in .rl"):
        connect(tmp_path / "graph.db")
    with pytest.raises(StoreError, match="not found"):
        connect(tmp_path / "missing.rl")
    with pytest.raises(StoreError, match="not found"):
        connect(tmp_path / "missing.rl", read_only=False)
    conn = connect(movies_path)
    with pytest.raises(relate.Error):
        conn.execute("CREATE (:Nope)")
    conn.close()
    created = connect(tmp_path / "new.rl", read_only=False, create=True)
    created.execute("CREATE (:Thing)")
    created.close()


# ----------------------------------------------------------------------------- schema


def test_schema_of_a_multi_label_graph_with_relationship_properties(movies_path):
    conn = connect(movies_path)
    schema = read_schema(conn, "movies")
    conn.close()
    assert schema.graph == "movies" and schema.target == RELATE and not schema.sampled
    assert schema.labels == ("Actor", "Movie", "Person")
    assert [n.count for n in schema.nodes] == [2, 2, 3]
    # multi-label nodes give their properties to every label they carry
    assert [p.name for p in schema.node("Actor").properties] == ["born", "name"]
    person = schema.node("Person")
    assert (person.property("born").type, person.property("name").type) == ("INTEGER", "STRING")
    assert (person.property("born").minimum, person.property("born").maximum) == (1964, 1967)
    assert person.property("name").values == ("Carrie-Anne Moss", "Keanu Reeves", "Lana Wachowski")
    assert person.property("name").values_complete
    movie = schema.node("Movie")
    assert movie.property("genres").type == "LIST" and movie.property("genres").values == ()
    assert movie.property("tagline").values == ("Welcome to the Real World",)
    assert schema.relationship_types == ("ACTED_IN", "DIRECTED")
    acted = schema.relationship("ACTED_IN")
    assert acted.count == 3
    assert acted.endpoints == (("Actor", "Movie"), ("Person", "Movie"))
    assert [(p.name, p.type) for p in acted.properties] == [
        ("billing", "INTEGER"),
        ("roles", "LIST"),
    ]
    assert acted.property("billing").values == (1, 2)
    directed = schema.relationship("DIRECTED")
    assert directed.endpoints == (("Person", "Movie"),) and directed.properties == ()


def test_schema_of_a_graph_with_a_self_relationship_dates_and_long_text(commits_path):
    conn = connect(commits_path)
    schema = read_schema(conn, "commits")
    conn.close()
    assert schema.labels == ("Author", "Commit", "File")
    assert schema.relationship("CO_CHANGED").endpoints == (("File", "File"),)
    assert schema.relationship("CO_CHANGED").property("times").values == (4,)
    assert schema.relationship("TOUCHED").count == 3
    commit = schema.node("Commit")
    day = commit.property("day")
    assert (day.type, day.minimum, day.maximum) == ("DATE", "2024-01-05", "2024-03-09")
    assert day.values == ("2024-01-05", "2024-03-09")
    message = commit.property("message")
    # free text is not offered as a value list: one truncated example only
    assert not message.values_complete and len(message.values) == 1
    assert len(message.values[0]) == 80 and LONG_MESSAGE.startswith(message.values[0])
    extension = schema.node("File").property("extension")
    assert extension.values == ("md", "py") and extension.values_complete


def test_schema_of_a_graph_with_isolated_labels_booleans_and_local_datetimes(support_path):
    conn = connect(support_path)
    schema = read_schema(conn, "support")
    conn.close()
    assert schema.labels == ("Customer", "Marker", "Region", "Team", "Ticket")
    marker = schema.node("Marker")
    assert (marker.count, marker.properties) == (1, ())
    assert schema.node("Region").property("code").values == ("EU",)
    customer = schema.node("Customer")
    assert customer.property("active").type == "BOOLEAN"
    assert customer.property("active").values == (False, True)
    assert customer.property("score").type == "FLOAT"
    assert (customer.property("score").minimum, customer.property("score").maximum) == (2.25, 4.5)
    opened = schema.node("Ticket").property("opened_at")
    assert opened.type == "LOCAL DATETIME"
    assert (opened.minimum, opened.maximum) == ("2025-02-01T09:30:00", "2025-02-03T14:00:00")
    # one relationship type connecting two different start labels
    assert schema.relationship("ASSIGNED_TO").endpoints == (
        ("Customer", "Team"),
        ("Ticket", "Team"),
    )
    assert schema.relationship("RAISED").endpoints == (("Customer", "Ticket"),)


def test_three_graphs_have_distinct_fingerprints_and_stable_descriptions(
    movies_path, commits_path, support_path
):
    schemas = []
    for name, path in (("m", movies_path), ("c", commits_path), ("s", support_path)):
        conn = connect(path)
        schemas.append(read_schema(conn, name))
        again = read_schema(conn, name)
        conn.close()
        assert again == schemas[-1] and again.describe() == schemas[-1].describe()
    assert len({s.fingerprint for s in schemas}) == 3
    assert "- (:File)-[:CO_CHANGED {times INTEGER one of [4]}]->(:File)" in schemas[1].describe()


def test_schema_sampling_caps_profiles_and_says_so(tmp_path):
    conn = connect(tmp_path / "many.rl", read_only=False, create=True)
    conn.execute("UNWIND range(1, 40) AS i CREATE (:Item {n: i, kind: 'k' + toString(i % 2)})")
    full = read_schema(conn, "many")
    capped = read_schema(conn, "many", sample=10)
    conn.close()
    kind = full.node("Item").property("kind")
    assert kind.values == ("k0", "k1") and kind.values_complete and not full.sampled
    assert full.node("Item").property("n").values_complete is False  # 40 distinct values
    assert len(full.node("Item").property("n").values) == 3
    assert capped.sampled and capped.node("Item").count == 40
    assert not capped.node("Item").property("kind").values_complete
    assert capped.fingerprint == full.fingerprint


def test_schema_of_an_empty_store(tmp_path):
    conn = connect(tmp_path / "empty.rl", read_only=False, create=True)
    schema = read_schema(conn, "empty")
    conn.close()
    assert schema.nodes == () and schema.relationships == ()


# ----------------------------------------------------------------------------- read-only check


@pytest.mark.parametrize(
    "query,query_type",
    [
        ("CREATE (:Person {name: 'x'})", "w"),
        ("MATCH (p:Person) SET p.born = 1 RETURN p.name", "rw"),
        ("MATCH (p:Person) DETACH DELETE p", "w"),
        ("MERGE (p:Person {name: $name})", "w"),
        ("CREATE INDEX person_name FOR (p:Person) ON (p.name)", "s"),
    ],
)
def test_check_read_only_rejects_writes_and_schema_changes(movies_path, query, query_type):
    conn = connect(movies_path)
    check = check_read_only(conn, query, {"name": "x"})
    conn.close()
    assert not check.ok and check.query_type == query_type and check.error


def test_check_read_only_accepts_reads_and_reports_syntax_errors(movies_path):
    conn = connect(movies_path)
    good = check_read_only(
        conn, "MATCH (p:Person) WHERE p.name = $name RETURN p.born", {"name": "x"}
    )
    bad = check_read_only(conn, "MATCH (p:Person RETURN p")
    conn.close()
    assert good.ok and good.query_type == "r" and good.error == ""
    assert not bad.ok and bad.query_type == "" and "syntax error" in bad.error


# ----------------------------------------------------------------------------- execution


def test_run_query_passes_parameters_and_returns_plain_rows(movies_path):
    conn = connect(movies_path)
    query = CompiledQuery(
        "MATCH (p:Person)-[r:ACTED_IN]->(m:Movie {title: $title}) "
        "RETURN p.name AS name, r.roles AS roles ORDER BY name",
        {"title": "The Matrix"},
    )
    result = run_query(conn, query)
    conn.close()
    assert result.columns == ("name", "roles")
    assert result.rows == (("Carrie-Anne Moss", ["Trinity"]), ("Keanu Reeves", ["Neo"]))
    assert not result.truncated and result.elapsed_s >= 0


def test_run_query_treats_parameter_text_as_data_not_cypher(movies_path):
    conn = connect(movies_path)
    hostile = "x'}) DETACH DELETE m //"
    query = CompiledQuery("MATCH (m:Movie {title: $title}) RETURN m.title AS t", {"title": hostile})
    assert run_query(conn, query).rows == ()
    count = CompiledQuery("MATCH (m:Movie) RETURN count(m) AS n")
    assert run_query(conn, count).rows == ((2,),)
    conn.close()


def test_run_query_caps_rows_and_converts_temporals_and_nodes(support_path):
    conn = connect(support_path)
    capped = run_query(conn, CompiledQuery("MATCH (n) RETURN labels(n)[0] AS l"), row_cap=3)
    assert len(capped.rows) == 3 and capped.truncated
    exact = run_query(conn, CompiledQuery("MATCH (n:Ticket) RETURN n.key AS k"), row_cap=2)
    assert len(exact.rows) == 2 and not exact.truncated
    rows = run_query(
        conn,
        CompiledQuery(
            "MATCH (c:Customer)-[r:RAISED]->(t:Ticket {key: $key}) RETURN t.opened_at AS at, c, r",
            {"key": "T-1"},
        ),
    ).rows
    conn.close()
    at, customer, raised = rows[0]
    assert at == "2025-02-01T09:30:00"
    assert customer["labels"] == ["Customer"] and customer["properties"]["tier"] == "gold"
    assert raised == {"type": "RAISED", "properties": {}}


def test_run_query_refuses_writes_before_running_them(tmp_path):
    conn = connect(tmp_path / "w.rl", read_only=False, create=True)
    conn.execute("CREATE (:Thing {n: 1})")
    for text in ("MATCH (t:Thing) DETACH DELETE t", "MATCH (t:Thing) SET t.n = 2 RETURN t.n"):
        with pytest.raises(NotReadOnlyError, match="refusing to run"):
            run_query(conn, CompiledQuery(text))
    with pytest.raises(NotReadOnlyError, match="syntax error"):
        run_query(conn, CompiledQuery("MATCH (t:Thing RETURN t"))
    assert conn.execute("MATCH (t:Thing) RETURN t.n AS n").data() == [{"n": 1}]
    conn.close()


def test_run_query_times_out_and_restores_the_connection_timeout(movies_path):
    conn = connect(movies_path)
    slow = CompiledQuery(
        "UNWIND range(1, 3000) AS a UNWIND range(1, 3000) AS b UNWIND range(1, 100) AS c "
        "RETURN count(*) AS n"
    )
    before = conn.statement_timeout
    with pytest.raises(QueryTimeoutError, match="1s statement timeout"):
        run_query(conn, slow, timeout_s=1)
    assert conn.statement_timeout == before
    conn.close()


def test_run_query_reports_runtime_failures_and_foreign_targets(movies_path):
    conn = connect(movies_path)
    with pytest.raises(StoreError, match="query failed"):
        run_query(conn, CompiledQuery("MATCH (m:Movie) RETURN m.title AS t, 1 / 0 AS boom"))
    sql = CompiledQuery("SELECT 1", target=QueryTarget("postgres", "sql"))
    with pytest.raises(UnsupportedTargetError, match="postgres/sql"):
        run_query(conn, sql)
    conn.close()
