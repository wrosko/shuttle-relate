import pytest
import relate

from shuttle.errors import StoreError
from shuttle.graph import connect, read_schema, stored_values
from shuttle.text import content_tokens
from tests.conftest import build


def test_a_value_named_in_the_question_comes_first(movies_path):
    conn = connect(movies_path)
    question = "Which movies did Keanu Reeves act in with Moss?"
    values = stored_values(conn, "node", "Person", "name", question, content_tokens(question))
    assert values == ("Keanu Reeves", "Carrie-Anne Moss")


def test_partial_matches_are_ranked_by_terms_matched(commits_path):
    conn = connect(commits_path)
    values = stored_values(conn, "node", "File", "path", "the app file in src", ("app", "src"))
    assert values == ("src/app.py", "src/db.py")
    assert stored_values(conn, "node", "File", "path", "nothing relevant", ("zzz",)) == ()


def test_whole_word_matching_and_limit(support_path):
    conn = connect(support_path)
    # "EU" must not match inside "Europe"
    assert stored_values(conn, "node", "Region", "code", "tickets from Europe") == ()
    assert stored_values(conn, "node", "Region", "code", "tickets from the EU") == ("EU",)
    question = "status open or closed"
    values = stored_values(conn, "node", "Ticket", "status", question, limit=1)
    assert len(values) == 1


def test_relationship_properties_and_unknown_kind(tmp_path):
    path = build(
        tmp_path / "deps.rl",
        ["CREATE (:S {name: 'a'})-[:DEPENDS_ON {kind: 'hard'}]->(:S {name: 'b'})"],
    )
    conn = connect(path)
    assert stored_values(conn, "relationship", "DEPENDS_ON", "kind", "any hard deps?") == ("hard",)
    with pytest.raises(StoreError):
        stored_values(conn, "edge", "DEPENDS_ON", "kind", "x")


def test_grounding_works_on_a_read_only_store_and_writes_nothing(movies_path):
    conn = connect(movies_path)
    stored_values(conn, "node", "Movie", "title", "The Matrix", ("matrix",))
    with pytest.raises(relate.Error):
        conn.execute("CREATE (:X)")


def test_a_node_with_two_labels_gives_its_properties_to_both(tmp_path):
    path = build(
        tmp_path / "people.rl",
        [
            "CREATE (:Employee:Manager {name: 'Ada', level: 3}), (:Employee {name: 'Bo'}),"
            " (:Manager:Employee {name: 'Cy', level: 2})"
        ],
    )
    schema = read_schema(connect(path), "people")
    assert schema.labels == ("Employee", "Manager")
    assert [p.name for p in schema.node("Manager").properties] == ["level", "name"]
    assert [p.name for p in schema.node("Employee").properties] == ["level", "name"]
    assert schema.node("Employee").count == 3 and schema.node("Manager").count == 2
