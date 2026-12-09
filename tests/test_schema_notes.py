"""Schema notes: optional meanings for labels, relationship types and properties, from a file
beside the store or the memory store. FakeProvider only; stores in tmp_path."""

import shutil
from pathlib import Path

import pytest

from shuttle.demo.generate import generate
from shuttle.errors import ConfigError
from shuttle.graph import Ledger, load_schema_notes
from shuttle.misspath import WriterSettings
from shuttle.misspath.prompt import describe_schema, stable_text
from shuttle.pipeline import AskSettings, ask, open_graph, with_ledger_notes
from shuttle.providers import FakeProvider

NOTES = Path(__file__).resolve().parents[1] / "data" / "company.schema-notes.toml"


@pytest.fixture(scope="module")
def company(tmp_path_factory):
    store = tmp_path_factory.mktemp("company") / "company.rl"
    generate(7, "tiny", store)
    return store


def test_the_demo_notes_cover_every_relationship_type_in_one_line(company):
    graph = open_graph(company, notes=NOTES)
    notes = load_schema_notes(NOTES)
    assert set(graph.schema.relationship_types) <= set(notes.relationships)
    assert all(r.description for r in graph.schema.relationships)
    assert all("\n" not in v for v in notes.relationships.values())


def test_without_notes_the_schema_text_is_unchanged_and_with_them_it_says_what_things_mean(
    company, tmp_path, monkeypatch
):
    monkeypatch.delenv("SHUTTLE_SCHEMA_NOTES", raising=False)
    plain = open_graph(company)  # no notes file beside it
    noted = open_graph(company, notes=NOTES)
    assert not plain.schema.described and noted.schema.described
    assert noted.schema.fingerprint == plain.schema.fingerprint
    caused = "- (:Incident)-[:CAUSED_BY]->(:Deployment): the incident was caused by"
    assert caused in describe_schema(noted.schema) and caused not in describe_schema(plain.schema)
    assert "-- the incident was caused by the deployment" in noted.schema.compact()
    assert " -- " not in plain.schema.compact() and " -- " not in plain.schema.describe()
    # the notes are in the cached stable part of the writer prompt
    assert "caused by the deployment" in stable_text(noted.schema, WriterSettings())
    # beside the store, or named by the environment, or switched off
    copy = tmp_path / "company.rl"
    shutil.copyfile(company, copy)
    shutil.copyfile(NOTES, tmp_path / "company.schema-notes.toml")
    assert open_graph(copy).schema.described
    assert not open_graph(copy, notes=False).schema.described
    monkeypatch.setenv("SHUTTLE_SCHEMA_NOTES", "off")
    assert not open_graph(copy).schema.described


def test_a_notes_file_with_unknown_tables_or_multi_line_values_is_refused(tmp_path):
    bad = tmp_path / "n.toml"
    bad.write_text('[relations]\nX = "y"\n')
    with pytest.raises(ConfigError, match="unknown tables"):
        load_schema_notes(bad)
    bad.write_text('[relationships]\nX = """a\nb"""\n')
    with pytest.raises(ConfigError, match="one-line"):
        load_schema_notes(bad)


def test_notes_recorded_in_the_memory_store_reach_the_writer_prompt(company, tmp_path):
    graph = open_graph(company, notes=False)
    ledger = Ledger.open(tmp_path / "memory.rl")
    assert with_ledger_notes(graph, ledger) is graph
    ledger.set_schema_note(graph.name, "relationship", "OWNS", "the team owns the service")
    noted = with_ledger_notes(graph, ledger)
    assert noted.schema.relationship("OWNS").description == "the team owns the service"
    refusing = {"answerable": False, "reading": "", "missing": "x", "cypher": "", "params": []}
    provider = FakeProvider({"answerable": 0.9}, lambda prompt: refusing)
    settings = AskSettings(writer=WriterSettings(mode="single"))
    ask("Which team owns the billing service?", graph, ledger, provider, settings)
    stable = [prompt.stable for prompt, _ in provider.generate_calls]
    assert stable and all("the team owns the service (" in text for text in stable)
