"""`shuttle templates search` and the shortlist threshold setting. Tmp stores, no network."""

import json

import pytest

from shuttle import cli
from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.graph import Ledger, TemplateStore, retrieval
from shuttle.providers.embedding import HashEmbedder
from shuttle.retrieve import search_templates
from tests.test_retrieval import SHAPES, add


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setenv("SHUTTLE_EMBEDDER", "hash")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    file = tmp_path / "registry.rl"
    ledger = Ledger.open(file)
    store = TemplateStore(ledger.conn)
    for key in SHAPES:
        add(store, key)
    ledger.close()
    return file


def search(path, capsys, *extra):
    code = cli.main(["templates", "search", "--ledger", str(path), *extra])
    return code, capsys.readouterr()


def test_the_threshold_is_a_setting_with_the_old_default(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    assert load_settings(env, cwd=tmp_path).shortlist_above == 150
    settings = load_settings({**env, "SHUTTLE_SHORTLIST_ABOVE": "25"}, cwd=tmp_path)
    assert settings.shortlist_above == 25 and "above 25 templates" in settings.describe()
    off = load_settings({**env, "SHUTTLE_SHORTLIST_ABOVE": "0"}, cwd=tmp_path)
    assert "off" in off.describe()
    assert "above 150 templates" in load_settings(env, cwd=tmp_path).describe()
    with pytest.raises(ConfigError, match="SHUTTLE_SHORTLIST_ABOVE"):
        load_settings({**env, "SHUTTLE_SHORTLIST_ABOVE": "-1"}, cwd=tmp_path)
    with pytest.raises(ConfigError, match="whole number"):
        load_settings({**env, "SHUTTLE_SHORTLIST_ABOVE": "many"}, cwd=tmp_path)


def test_search_is_read_only_and_says_when_the_indexes_are_missing(path, capsys):
    code, out = search(path, capsys, "Who directed a movie?")
    assert code != 0 and "--index" in out.err


def test_search_shows_score_and_arms_and_is_honest_about_the_hash_embedder(path, capsys):
    code, out = search(path, capsys, "Who directed a given movie?", "--index", "--json")
    assert code == 0
    found = json.loads(out.out)
    assert found["graph"] == "g" and found["arms"] == ["fulltext", "vector", "graph"]
    assert any("hashed bag of words" in n for n in found["notes"])
    top = found["hits"][0]
    assert top["id"] == "directors" and top["score"] > 0
    assert {"fulltext", "vector"} <= set(top["arms"])
    scores = [h["score"] for h in found["hits"]]
    assert scores == sorted(scores, reverse=True)

    # a second search needs no write: it runs against a read-only store, with --limit
    code, out = search(path, capsys, "How many tickets did a customer raise?", "--limit", "2")
    assert code == 0 and out.out.startswith("arms run: full-text, vector, graph")
    lines = [line for line in out.out.splitlines() if "[" in line]
    assert len(lines) == 2 and "tickets" in lines[0]


def test_without_an_embedder_the_vector_arm_is_left_out_and_says_so(path):
    ledger = Ledger.open(path)
    hashed = HashEmbedder()
    retrieval.ensure_indexes(ledger.conn)
    retrieval.index_templates(ledger.conn, hashed.embed, hashed.name)
    from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE

    retrieval.refresh_servable(ledger.conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    report = search_templates("overdue invoices", ledger.conn, "g", None)
    assert report.arms == ("fulltext", "graph")
    assert report.hits[0].template.id == "invoices"
    assert all("vector" not in h.arms for h in report.hits)
    assert any("no embedder" in n for n in report.notes)
    other = search_templates("overdue invoices", ledger.conn, "g", HashEmbedder(dims=256))
    assert "vector" in other.arms
    ledger.close()
