"""Embedder choice, fallback, query prompts, search texts, re-embedding and the measurement
helpers. No weights are loaded and nothing is downloaded unless SHUTTLE_REAL_EMBED=1."""

import json
import math
import os

import pytest

from shuttle import cli
from shuttle.config import load_settings
from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE
from shuttle.errors import ConfigError
from shuttle.graph import Ledger, TemplateStore, retrieval, teach
from shuttle.graph.search_eval import arm_ranking, schema_distractors
from shuttle.pipeline import open_graph
from shuttle.providers import embedding
from shuttle.providers.embedding import (
    HashEmbedder,
    SentenceTransformerEmbedder,
    default_embedder,
    embed_question,
)
from shuttle.retrieve import embed_memory
from tests.test_retrieval import SHAPES, add


@pytest.fixture
def fresh(monkeypatch):
    """A clean embedder cache, with no SHUTTLE_EMBEDDER in the environment."""
    monkeypatch.setattr(embedding, "_cache", {})
    monkeypatch.delenv("SHUTTLE_EMBEDDER", raising=False)


class Recording:
    """Stands in for a sentence-transformers model: records the prompt and truncation."""

    def __init__(self):
        self.calls = []

    def encode(self, texts, prompt_name, truncate_dim, convert_to_numpy):
        self.calls.append((prompt_name, truncate_dim))
        return [[3.0, 4.0] + [0.0] * (truncate_dim - 2) for _ in texts]


def gemma_without_weights(**kwargs):
    embedder = object.__new__(SentenceTransformerEmbedder)
    embedder._model = Recording()
    embedder.dims = 256
    embedder.query_prompt = kwargs.get("query_prompt", "query")
    embedder.document_prompt = kwargs.get("document_prompt", "document")
    embedder.name = "embeddinggemma-2@256"
    return embedder


def test_the_embedder_is_a_checked_setting_shown_by_config(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    assert load_settings(env, cwd=tmp_path).embedder == "auto"
    settings = load_settings({**env, "SHUTTLE_EMBEDDER": "hash"}, cwd=tmp_path)
    assert settings.embedder == "hash" and "embedder  hash: hash-bow@256" in settings.describe()
    with pytest.raises(ConfigError, match="SHUTTLE_EMBEDDER must be one of"):
        load_settings({**env, "SHUTTLE_EMBEDDER": "bert"}, cwd=tmp_path)


def test_the_environment_wins_over_the_configured_choice(fresh, monkeypatch):
    embedding.configure("embeddinggemma")
    assert embedding.embedder_choice() == "embeddinggemma"
    monkeypatch.setenv("SHUTTLE_EMBEDDER", "hash")
    assert embedding.embedder_choice() == "hash"
    assert isinstance(default_embedder(), HashEmbedder)


def test_a_missing_extra_falls_back_to_hash_with_one_line(fresh, monkeypatch, capsys):
    def missing(choice):
        raise ImportError("No module named 'sentence_transformers'")

    monkeypatch.setattr(embedding, "load_embedder", missing)
    embedding.configure("embeddinggemma")
    assert isinstance(default_embedder(), HashEmbedder)
    err = capsys.readouterr().err.strip().splitlines()
    assert err == [
        "shuttle: embedder embeddinggemma needs the `gemma` extra (uv sync --extra gemma); "
        "using the hash embedder"
    ]
    default_embedder()  # cached: said once
    assert capsys.readouterr().err == ""


def test_auto_falls_back_quietly(fresh, monkeypatch, capsys):
    def missing(choice):
        raise ImportError("no model2vec")

    monkeypatch.setattr(embedding, "load_embedder", missing)
    assert isinstance(default_embedder(), HashEmbedder)
    assert capsys.readouterr().err == ""


def test_planned_name_loads_nothing_and_knows_the_fallback(fresh, monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    embedding.configure("embeddinggemma")
    assert embedding.planned_name() == "hash-bow@256"
    monkeypatch.setenv("SHUTTLE_EMBEDDER", "hash")
    assert embedding.planned_name() == "hash-bow@256"


def test_gemma_prefixes_questions_and_stored_texts_and_truncates():
    embedder = gemma_without_weights()
    stored = embedder.embed(["a stored question"])
    asked = embed_question(embedder, "the user's question")
    assert embedder._model.calls == [("document", 256), ("query", 256)]
    assert len(stored[0]) == 256 and math.isclose(sum(x * x for x in asked), 1.0)
    assert embedder.embed([]) == ()


def test_embed_question_uses_embed_when_there_is_no_query_side():
    class Plain:
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    assert embed_question(Plain(), "q") == (1.0, 0.0)


def test_fields_text_names_the_fields_and_their_meanings():
    text = retrieval.fields_text(
        "Which invoices are overdue?", "", [["Invoice.status", "payment state", ""],
                                            ["Invoice.amt_1", "", "the amount billed"]]
    )  # fmt: skip
    assert text == (
        "Which invoices are overdue? invoice status: payment state. invoice amt 1: the amount "
        "billed."
    )


@pytest.fixture
def registry_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SHUTTLE_EMBEDDER", "hash")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    path = tmp_path / "registry.rl"
    ledger = Ledger.open(path)
    store = TemplateStore(ledger.conn)
    for key in SHAPES:
        add(store, key)
    ledger.close()
    return path


def test_text_modes_and_force_decide_what_is_re_embedded(registry_path):
    ledger = Ledger.open(registry_path)
    conn, embedder = ledger.conn, HashEmbedder()
    retrieval.ensure_indexes(conn)
    assert retrieval.index_templates(conn, embedder.embed, embedder.name) == len(SHAPES)
    assert retrieval.index_templates(conn, embedder.embed, embedder.name) == 0
    assert retrieval.index_templates(conn, embedder.embed, embedder.name, force=True) == 8
    # a change of text is a change: every template is re-embedded with its fields
    assert retrieval.index_templates(conn, embedder.embed, embedder.name, text="fields") == 8
    stored = conn.execute("MATCH (t:Template {id: 'invoices'}) RETURN t.search_text AS s")
    assert "invoice status." in stored.data()[0]["s"]
    with pytest.raises(Exception, match="must be one of"):
        retrieval.index_templates(conn, embedder.embed, embedder.name, text="cypher")
    ledger.close()


def test_embed_memory_dry_run_counts_and_writes_nothing(registry_path):
    ledger = Ledger.open(registry_path)
    planned = embed_memory(ledger.conn, "hash-bow@256", dry_run=True)
    assert (planned.templates, planned.templates_embedded, planned.dry_run) == (8, 8, True)
    assert not retrieval.index_state(ledger.conn)["vector"]
    done = embed_memory(ledger.conn, HashEmbedder())
    assert (done.templates_embedded, done.phrasings_embedded) == (8, 0)
    assert embed_memory(ledger.conn, HashEmbedder(), dry_run=True).templates_embedded == 0
    assert embed_memory(ledger.conn, HashEmbedder(), rebuild=True).templates_embedded == 8
    ledger.close()


def test_shuttle_embed_command(registry_path, capsys):
    assert cli.main(["embed", "--ledger", str(registry_path), "--dry-run"]) == 0
    assert "would embed 8 of 8 templates" in capsys.readouterr().out
    assert cli.main(["embed", "--ledger", str(registry_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["embedder"] == "hash-bow@256" and report["templates_embedded"] == 8
    assert cli.main(["embed", "--ledger", str(registry_path), "--rebuild"]) == 0
    out = capsys.readouterr().out
    assert "embedded 8 of 8" in out and "matches spelling, not meaning" in out


def test_arm_ranking_matches_the_fused_statements_arms(registry_path):
    ledger = Ledger.open(registry_path)
    conn, embedder = ledger.conn, HashEmbedder()
    retrieval.ensure_indexes(conn)
    retrieval.index_templates(conn, embedder.embed, embedder.name)
    retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    question = "Which invoices are overdue?"
    qvec = embedder.embed([question])[0]
    assert arm_ranking(conn, "fulltext", "g", question, None)[0] == "invoices"
    assert arm_ranking(conn, "vector", "g", question, qvec)[0] == "invoices"
    teach.ensure_indexes(conn)
    assert arm_ranking(conn, "phrasing_text", "g", question, None) == ()
    ledger.close()


def test_schema_distractors_register_as_valid_read_only_templates(movies_path, ledger):
    from shuttle.evaluation import pad_registry

    graph = open_graph(movies_path)
    made = schema_distractors(graph.schema)
    assert made and all("$" not in q for q, _, _ in made)
    assert all(isinstance(p, dict) for _, _, p in made)
    added = pad_registry(graph, ledger, 6)
    assert added == len(TemplateStore(ledger.conn, read_only=True).list(graph.name)) == 6


@pytest.mark.skipif(os.environ.get("SHUTTLE_REAL_EMBED") != "1", reason="downloads weights")
def test_embeddinggemma_real_weights():
    embedder = SentenceTransformerEmbedder(document_prompt="document")
    a, b, c = embedder.embed(
        ["Which invoices are overdue?", "Who is on call for a service?", "Unpaid bills past due"]
    )
    asked = embed_question(embedder, "show me late invoices")
    assert len(a) == 256 and embedder.name == "embeddinggemma-2@256"

    def dot(x, y):
        return sum(p * q for p, q in zip(x, y, strict=True))

    assert dot(asked, a) > dot(asked, b) and dot(asked, c) > dot(asked, b)
    embedder.close()
