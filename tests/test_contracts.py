import dataclasses
import pathlib

import pytest

from shuttle import contracts
from shuttle.contracts import (
    RELATE,
    CompiledQuery,
    DecisionQuestion,
    DecisionType,
    NodeType,
    Option,
    Prompt,
    PropertyInfo,
    QueryTarget,
    QueryTemplate,
    Question,
    RelationshipType,
    SchemaSummary,
)


def test_every_contract_is_a_frozen_dataclass():
    classes = [
        c
        for c in vars(contracts).values()
        if dataclasses.is_dataclass(c) and c.__module__ == contracts.__name__
    ]
    assert len(classes) >= 20
    for cls in classes:
        assert cls.__dataclass_params__.frozen, cls.__name__


def test_contracts_module_imports_no_io_or_other_layers():
    source = pathlib.Path(contracts.__file__).read_text()
    for banned in ("import relate", "import httpx", "import anthropic", "import os", "pathlib"):
        assert banned not in source
    for banned in ("shuttle.graph", "shuttle.providers", "shuttle.config"):
        assert f"from {banned}" not in source and f"import {banned}" not in source


def test_question_id_is_stable_and_graph_scoped():
    a = Question("Who directed  The Matrix?", "movies")
    assert a.id == Question("Who directed The Matrix?", "movies").id
    assert a.id != Question("Who directed The Matrix?", "other").id
    with pytest.raises(dataclasses.FrozenInstanceError):
        a.text = "changed"


def test_decision_key_depends_on_state_and_options_but_not_on_model():
    q = DecisionQuestion("start", DecisionType.CHOICE, "pick", (Option("A", "a"), Option("B")))
    assert q.key("s") == q.key("s")
    assert q.key("s") != q.key("other state")
    fewer = dataclasses.replace(q, options=(Option("A", "a"),))
    assert q.key("s") != fewer.key("s")


def test_prompt_key_covers_both_parts_and_schema():
    p = Prompt("stable", "content")
    assert p.key({"type": "object"}) == Prompt("stable", "content").key({"type": "object"})
    assert p.key({"type": "object"}) != Prompt("stable", "other").key({"type": "object"})
    assert p.key({"type": "object"}) != p.key({"type": "array"})


def test_queries_templates_and_schema_carry_a_target():
    assert QueryTarget() == RELATE == QueryTarget("relate", "cypher")
    assert CompiledQuery("RETURN 1").target == RELATE
    assert QueryTemplate("t1", "RETURN $x").target == RELATE
    assert SchemaSummary("g").target == RELATE
    sql = QueryTarget("postgres", "sql")
    assert CompiledQuery("SELECT 1", target=sql).id != CompiledQuery("SELECT 1").id
    assert SchemaSummary("g", target=sql).fingerprint != SchemaSummary("g").fingerprint


def _schema(count=3, values=("gold", "free")):
    return SchemaSummary(
        "g",
        (
            NodeType(
                "Customer",
                count,
                (
                    PropertyInfo("tier", "STRING", values, True),
                    PropertyInfo("score", "FLOAT", (), False, 1.0, 4.5),
                ),
            ),
            NodeType("Team", 1, ()),
        ),
        (RelationshipType("ASSIGNED_TO", 2, (("Customer", "Team"),), ()),),
    )


def test_schema_fingerprint_tracks_structure_not_data():
    assert _schema().fingerprint == _schema(count=99, values=("x",)).fingerprint
    renamed = dataclasses.replace(_schema(), nodes=(NodeType("Client", 3, ()),))
    assert renamed.fingerprint != _schema().fingerprint


def test_schema_describe_is_deterministic_and_complete():
    text = _schema().describe()
    assert text == _schema().describe()
    assert 'tier STRING one of ["free", "gold"]' not in text  # order is the stored order
    assert 'tier STRING one of ["gold", "free"]' in text
    assert "score FLOAT [1.0..4.5]" in text
    assert "- Team (1 nodes): (no properties)" in text
    assert "- (:Customer)-[:ASSIGNED_TO]->(:Team)" in text
    assert _schema().labels == ("Customer", "Team")
    assert _schema().node("Customer").property("tier").values_complete
    assert _schema().relationship("ASSIGNED_TO").endpoints == (("Customer", "Team"),)
    assert _schema().node("Nope") is None
