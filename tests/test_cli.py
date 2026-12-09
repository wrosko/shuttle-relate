"""The command line, with the fake decide backend. No network, no key."""

import json

import pytest

from shuttle.cli import main
from shuttle.graph import Ledger


@pytest.fixture
def env(tmp_path, monkeypatch, movies_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")  # picks the first option of each menu
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.delenv("SHUTTLE_ORDER", raising=False)
    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "off")  # registry only, as before the miss path
    return ["--store", str(movies_path), "--ledger", str(tmp_path / "ledger.rl")]


ADD = [
    "templates", "add", "--question", "Which movies did Keanu Reeves act in?", "--cypher",
    "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) RETURN m.title AS title",
    "--literals", "--by", "tester",
]  # fmt: skip


def test_templates_add_list_approve_impact_and_ask(env, capsys, tmp_path):
    ledger = ["--ledger", env[3]]
    assert main([*ADD, *env, "--dry-run"]) == 0
    assert "nothing written" in capsys.readouterr().out
    assert not (tmp_path / "ledger.rl").exists() or main(["templates", "list", *ledger]) == 0

    assert main([*ADD, *env]) == 0
    template_id = capsys.readouterr().out.split()[0]
    assert main(["templates", "list", *ledger]) == 0
    assert f"{template_id}  proposed (not approved; written by tester)" in capsys.readouterr().out

    # a proposed template is not served
    assert main(["ask", "Keanu Reeves movies?", *env]) == 0
    assert "refused (not_approved)" in capsys.readouterr().out
    assert main(["templates", "approve", template_id, "--by", "reviewer", *ledger]) == 0
    assert "approved (approved by reviewer" in capsys.readouterr().out

    assert main(["ask", "Keanu Reeves movies?", *env, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would try registry -> generator" in out and template_id in out

    assert main(["ask", "Carrie-Anne Moss movies?", *env, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["status"] == "answered" and answer["path"] == "registry"
    assert answer["rows"] == [["The Matrix"]] and answer["template_id"] == template_id

    assert main(["explain", answer["answer_id"], *ledger]) == 0
    out = capsys.readouterr().out
    assert "template = " in out and "param-p1 = Carrie-Anne Moss" in out

    assert main(["templates", "impact", "Person", *env]) == 0
    out = capsys.readouterr().out
    assert "via Person, Person.name  answers: 1" in out and "1 templates depend on Person" in out

    assert main(["replay", *env]) == 0
    assert "2 answers replayed, 0 diverged, 0 model calls" in capsys.readouterr().out


def test_correct_recompiles_and_dry_run_writes_nothing(env, capsys):
    ledger_path = env[3]
    assert main([*ADD, *env, "--approved-by", "reviewer"]) == 0
    assert main(["ask", "Carrie-Anne Moss movies?", *env, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out.splitlines()[-1])
    ledger = Ledger.open(ledger_path)
    decision = next(d for d in ledger.iter_decisions() if d.slot == "param-p1")
    ledger.close()

    correct = ["correct", decision.id, "Keanu Reeves", "--by", "reviewer", *env]
    assert main([*correct, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would change param-p1 from Carrie-Anne Moss to Keanu Reeves" in out
    assert "answers that would be recompiled: 1" in out

    assert main(correct) == 0
    out = capsys.readouterr().out
    assert f"recompiled {answer['answer_id']}" in out and '"Speed"' in out

    ledger = Ledger.open(ledger_path, read_only=True)
    assert len(list(ledger.iter_answers())) == 2
    assert sum(d.method == "human" for d in ledger.iter_decisions()) == 1
    ledger.close()


def test_errors_print_one_line(env, capsys, tmp_path):
    assert main(["ask", "q", "--store", str(tmp_path / "missing.rl"), "--ledger", env[3]]) == 2
    err = capsys.readouterr().err
    assert err.startswith("shuttle: ") and len(err.strip().splitlines()) == 1
    assert main(["explain", "nope", "--ledger", str(tmp_path / "none.rl")]) == 2
    assert "ledger not found" in capsys.readouterr().err
    assert main(["ask", "q", "--store", env[1]]) == 2
    assert "SHUTTLE_LEDGER" in capsys.readouterr().err
    assert main(["ask", "q", *env, "--order", "registry,magic"]) == 2
    assert "unknown rung" in capsys.readouterr().err
    bad = ["templates", "add", "--question", "q", "--cypher", "MATCH (x:Nope) RETURN x",
           "--by", "t", *env]  # fmt: skip
    assert main(bad) == 2
    assert "label Nope" in capsys.readouterr().err
    # a dry run checks what it can: an unknown answer id is the same one-line error
    assert main(["ask", "Who directed The Matrix?", *env]) == 0
    capsys.readouterr()
    assert main(["resolve", "nope", "1", *env, "--dry-run"]) == 2
    assert "no answer with id 'nope'" in capsys.readouterr().err


def test_a_provider_out_of_budget_prints_one_line(env, capsys, monkeypatch):
    from shuttle import cli
    from shuttle.errors import QuotaError
    from shuttle.providers import FakeProvider

    class OutOfBudget(FakeProvider):
        def generate(self, prompt, schema):
            raise QuotaError("Anthropic", "You have reached your specified API usage limits")

    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "agreement")
    monkeypatch.setattr(cli, "_provider", lambda settings, ledger: OutOfBudget({"answerable": 0.9}))
    assert main(["ask", "Who directed The Matrix?", *env]) != 0
    captured = capsys.readouterr()
    assert captured.err.count("\n") == 1 and "Traceback" not in captured.err
    assert "Anthropic is not accepting calls: usage limit or credit exhausted" in captured.err
