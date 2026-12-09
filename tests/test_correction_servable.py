"""After a correction the old stored query is not served on any path, and its derived
`:Servable` label agrees with the trust rule. Also what `recall` and `impact` count.
FakeProvider only; stores in tmp_path."""

import asyncio

import pytest
from mcp import Client

from shuttle import recall, teach
from shuttle.cli import main
from shuttle.contracts import (
    EVIDENCE_CONTRADICTION,
    NEGATIVE_EVIDENCE,
    POSITIVE_EVIDENCE,
)
from shuttle.graph import Ledger, TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.mcp_server import build_server
from shuttle.pipeline import AskSettings, ask, open_graph
from shuttle.providers import FakeProvider
from shuttle.providers.embedding import HashEmbedder
from shuttle.retrieve import RetrievalSettings, search_templates
from tests.test_blindspots_store import WORDINGS, build_memory, decisions

RECORDED = WORDINGS[0][1]  # a question the old stored query answered, worded exactly so


@pytest.fixture
def mem(tmp_path):
    return build_memory(tmp_path)


class opened:
    def __init__(self, m, read_only=False):
        self.ledger = Ledger.open(m.ledger, read_only=read_only)
        self.graph = open_graph(m.data, notes=False)

    def __enter__(self):
        return self.ledger, self.graph

    def __exit__(self, *exc):
        self.ledger.close()
        self.graph.conn.close()


def correct(m, *, recompute):
    with opened(m) as (ledger, graph):
        recall.correct(ledger, graph, m.subject, new_id=m.opinion, by="lead")
        if recompute:
            recall.recompute(ledger, graph, m.subject, AskSettings())


def label_state(m):
    with opened(m, read_only=True) as (ledger, _):
        ids, labelled = retrieval.servable_state(ledger.conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    return ids, labelled


def no_model():
    """A provider whose every decision fails the test: the path must need no model call."""

    def decide(state, question):
        raise AssertionError(f"a model call was made: {question.id}")

    return FakeProvider(decide)


def listed_templates():
    """A provider that records the stored queries a decision was offered, and declines."""
    offered = []

    def decide(state, question):
        if question.id == "template":
            offered.extend(question.option_ids)
            return ("none", 0.9)
        return decisions()(state, question)

    return FakeProvider(decide), offered


# ------------------------------------------------------------------ the label


def test_the_label_follows_the_trust_rule_before_and_after_a_correction(mem):
    ids, labelled = label_state(mem)
    assert mem.subject in ids and mem.subject in labelled  # the precondition
    correct(mem, recompute=False)
    ids, labelled = label_state(mem)
    assert mem.subject not in ids  # the trust rule no longer serves it
    assert mem.subject not in labelled  # and neither does the label
    assert ids == labelled and mem.opinion in labelled


def test_any_negative_evidence_takes_the_label_off_at_once(mem):
    with opened(mem) as (ledger, _):
        TemplateStore(ledger.conn).add_evidence(mem.subject, EVIDENCE_CONTRADICTION, by="check")
    ids, labelled = label_state(mem)
    assert mem.subject not in ids and ids == labelled


# ------------------------------------------------------------------ exact repeat


def test_before_a_correction_the_recorded_question_is_served_by_the_old_query(mem):
    with opened(mem) as (ledger, graph):
        provider = no_model()
        got = ask(RECORDED, graph, ledger, provider, record=False)
    assert got.query.template_id == mem.subject and provider.decide_calls == []


def test_after_a_correction_the_recorded_question_is_served_by_the_correcting_query(mem):
    correct(mem, recompute=True)
    with opened(mem) as (ledger, graph):
        provider = no_model()
        got = ask(RECORDED, graph, ledger, provider, record=False)
    assert got.query.template_id == mem.opinion and provider.decide_calls == []
    with opened(mem) as (ledger, graph):  # and so does the teach-mode ask
        taught = teach.ask(RECORDED, graph, ledger, no_model())
    assert taught.template_id == mem.opinion


def test_without_a_recompute_the_old_query_is_not_served_for_the_recorded_question(mem):
    correct(mem, recompute=False)
    with opened(mem) as (ledger, graph):
        provider, offered = listed_templates()
        got = ask(RECORDED, graph, ledger, provider, record=False)
    assert mem.subject not in offered and mem.opinion in offered
    assert getattr(getattr(got, "query", None), "template_id", "") != mem.subject


# ------------------------------------------------------------------ the shortlist and search


def index(m):
    embedder = HashEmbedder()
    with opened(m) as (ledger, _):
        retrieval.ensure_indexes(ledger.conn)
        retrieval.index_templates(ledger.conn, embedder.embed, embedder.name)
        retrieval.refresh_servable(ledger.conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)


def test_the_shortlist_leaves_the_corrected_query_out(mem):
    index(mem)
    correct(mem, recompute=False)  # no refresh in between: the correction alone must do it
    with opened(mem, read_only=True) as (ledger, _):
        ranked = retrieval.hybrid_shortlist(ledger.conn, mem.graph, RECORDED, None)
    ids = [i for i, _ in ranked]
    assert mem.subject not in ids and mem.opinion in ids


def test_the_two_stage_match_is_never_offered_the_corrected_query(mem):
    index(mem)
    correct(mem, recompute=False)
    settings = AskSettings(retrieval=RetrievalSettings(above=1, fallback="all"))
    with opened(mem) as (ledger, graph):
        provider, offered = listed_templates()
        ask("Which tickets are of interest?", graph, ledger, provider, settings, record=False)
    assert offered and mem.subject not in offered


def test_read_only_search_is_current_after_a_correction_and_omits_the_old_query(mem):
    index(mem)
    correct(mem, recompute=False)
    embedder = HashEmbedder()
    with opened(mem, read_only=True) as (ledger, _):
        report = search_templates(RECORDED, ledger.conn, mem.graph, embedder)  # no --index
    found = [hit.template.id for hit in report.hits]
    assert mem.subject not in found and mem.opinion in found


# ------------------------------------------------------------------ teach mode and MCP


def test_nearest_stored_queries_do_not_list_the_corrected_one(mem):
    correct(mem, recompute=False)
    with opened(mem, read_only=True) as (ledger, _):
        near = memory.related(ledger.conn, mem.opinion, limit=10)
    assert mem.subject not in [r["template_id"] for r in near]


def test_teach_examples_show_the_corrected_query_as_unconfirmed_never_as_approved(mem):
    from shuttle.teach.brief import build_brief

    provider = FakeProvider()
    index(mem)
    with opened(mem) as (ledger, _):
        memory.ensure_indexes(ledger.conn)
        memory.index_phrasings(ledger.conn, provider.embed, provider.embedding_model)
    correct(mem, recompute=False)
    with opened(mem, read_only=True) as (ledger, graph):
        brief = build_brief(RECORDED, graph, ledger, provider)
    shown = {e.template_id: e for e in brief.examples}
    assert mem.subject in shown  # examples are leads, so unconfirmed queries are listed
    assert shown[mem.subject].trust == "low" and "unverified" in shown[mem.subject].note


def serve(m, provider):
    async def run(server):
        async with Client(server) as client:
            out = await client.call_tool("ask", {"question": RECORDED})
            assert not out.is_error, out.content
            return out.structured_content

    with opened(m) as (ledger, graph):
        server = build_server(graph, ledger, provider, AskSettings(), teach=teach.TeachSettings())
        return asyncio.run(run(server))


def test_the_mcp_ask_answers_the_recorded_question_from_the_correcting_query(mem):
    correct(mem, recompute=True)
    out = serve(mem, no_model())
    assert out["status"] == "answered" and out["template_id"] == mem.opinion
    assert mem.subject not in [r["template_id"] for r in out.get("related", [])]


# ------------------------------------------------------------------ what the two counts say


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")
    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "off")


def test_recall_says_how_many_answers_were_served_and_how_many_it_was_kept_from(mem, env, capsys):
    assert main(["recall", mem.subject[:8], "--ledger", str(mem.ledger)]) == 0
    text = capsys.readouterr().out
    assert "4 answers rested on it (3 served from it, 1 kept from it)" in text


def test_impact_says_its_past_answers_are_those_served_from_the_templates(mem, env, capsys):
    ledger = ["--ledger", str(mem.ledger)]
    assert main(["impact", "Ticket.status", "--graph", mem.graph, *ledger]) == 0
    text = capsys.readouterr().out
    assert "past answers are those served from the templates" in text
