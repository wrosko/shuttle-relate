"""The two-mode demo: record with scripted providers, replay from the recording, and the ways
replay must fail loudly. FakeProvider only; stores, recordings and caches in tmp_path."""

import dataclasses
import json
import re
import shutil
from pathlib import Path

import pytest

from shuttle import main
from shuttle.config import load_settings
from shuttle.demo import recording
from shuttle.demo.generate import generate
from shuttle.demo.scenario import DIVERGED, NOT_RECORDED, OK, STEPS, load_script
from shuttle.demo.setup import setup
from shuttle.errors import ConfigError, QuotaError
from shuttle.providers import FakeProvider, RoutedProvider

OPUS = "claude-opus-5-5"
HEADCOUNT = (
    "MATCH (e:Employee)-[:MEMBER_OF]->(t:Team {name: $team}) WHERE e.active = true "
    "RETURN e.role AS role, count(e) AS headcount ORDER BY headcount DESC, role"
)
HEADCOUNT_2 = (
    "MATCH (t:Team {name: $name})<-[:MEMBER_OF]-(e:Employee) WHERE e.active = true "
    "RETURN e.role AS role, count(*) AS headcount ORDER BY headcount DESC, role"
)
RENAMED = HEADCOUNT.replace("e.role", "e.job_title")
NO_ACTIVE = (
    "MATCH (c:Customer) WHERE NOT EXISTS { MATCH (c)-[:HAS_SUBSCRIPTION]->(s:Subscription) "
    "WHERE s.status = $status } RETURN c.id AS id, c.name AS name ORDER BY name"
)
NO_TRIAL = NO_ACTIVE.replace("ORDER BY name", "ORDER BY name LIMIT 1")
SCRIPT = {
    "graph": "company",
    "first": "What is the current headcount per role in Platform Core?",
    "paraphrase": "Break down the active Site Reliability team by role.",
    "ambiguous": {"question": "Who has no live subscription at the moment?", "choose": "1"},
    "teach": {
        "question": "How many invoices are there per status?",
        "query": "MATCH (i:Invoice) RETURN i.status AS status, count(*) AS invoices "
        "ORDER BY invoices DESC, status",
        "again": "Count the invoices by status.",
    },
    "unanswerable": "What is the salary of the chief executive?",
    "compound": {
        "question": "Compare the headcount per role of the Identity team and the Billing "
        "Systems team.",
        "why_step": 1,
    },
    "drift": {"label": "Employee", "from": "role", "to": "job_title", "rewrite": False},
    "correct": {"step": 2, "slot": "param-team", "choice": "Customer Success", "by": "tester"},
}


def out(cypher, reading, **params):
    return {
        "answerable": True,
        "reading": reading,
        "missing": "",
        "cypher": cypher,
        "params": [{"name": k, "value": str(v), "type": "string"} for k, v in params.items()],
    }


def write(prompt):
    """Two scripted writers: they agree on headcount questions and differ on subscriptions."""
    first = prompt.model == OPUS
    if "subscription" in prompt.content:
        if first:
            return out(NO_ACTIVE, "customers with no active subscription", status="active")
        return out(NO_TRIAL, "one customer with no active subscription", status="active")
    team = re.search(r"(?:in|active) ([A-Z][A-Za-z ]+?)(?: team|\?|\.)", prompt.content).group(1)
    if "job_title" in prompt.stable:
        return out(RENAMED, "active members of the team by job title", team=team)
    if first:
        return out(HEADCOUNT, "active members of the team, counted by role", team=team)
    return out(HEADCOUNT_2, "headcount by role", name=team)


def decide(state, question):
    def line(fragment):
        found = (x.split(":")[0] for x in state.splitlines() if fragment in x)
        return next((x for x in found if x in question.option_ids), "none")

    asked = re.search(r"User question: (.*)", state)
    text = asked.group(1) if asked else ""
    if question.id == "answerable":
        return 0.02 if "salary" in state else 0.9
    if question.id == "verify":
        return 0.9
    if question.id == "template":
        if "invoices" in text:
            return line("invoices are there per status")
        if "role" in text:
            return line("headcount per role")
        return line("live subscription") if "subscription" in text else "none"
    if question.id == "compound":
        return 0.9 if "Compare" in state else 0.1
    if question.id.startswith("step"):
        return line("headcount per role") if question.id == "step1" else "none"
    if question.id.startswith("value-"):
        value = re.search(r"with the value '([^']*)'", question.instructions).group(1)
        return 0.95 if value == "true" or value in state else 0.05
    if question.id.startswith("param-"):
        if question.type == "noul":
            return True
        wanted = json.loads(state)["question"]
        ids = question.option_ids
        return next((i for i in ids if i in wanted and i != "none"), ids[0])
    raise AssertionError(f"unscripted decision {question.id}")


class Blocked(FakeProvider):
    """A writer backend whose account is out of budget."""

    def generate(self, prompt, schema):
        raise QuotaError("Anthropic", "You have reached your specified API usage limits")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A tiny company graph, a script for it and empty recording and cache folders."""
    monkeypatch.setenv("SHUTTLE_ENV_FILE", str(tmp_path / "empty.env"))
    (tmp_path / "empty.env").write_text("")
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    store = tmp_path / "company.rl"
    generate(7, "tiny", store)
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "script.json").write_text(json.dumps(SCRIPT))
    return {"store": store, "folder": folder, "script": folder / "script.json", "tmp": tmp_path}


def record(world, generator=None, script=None, **options):
    fake = FakeProvider(decide, write)
    result = recording.record(
        script or world["script"], world["folder"], world["store"], load_settings(),
        world["tmp"] / "cache", backends=(fake, generator or fake), **options,
    )  # fmt: skip
    return result, fake


def replay(world, **options):
    return recording.run_replay(world["script"], world["folder"], world["store"], **options)


def statuses(result):
    return {step.key: step.status for step in result.steps}


def test_record_then_replay_runs_every_step_without_a_model(world):
    recorded, fake = record(world)
    assert [(s.key, s.detail) for s in recorded.steps if s.status != OK] == []
    assert statuses(recorded) == {key: OK for key, _, _ in STEPS}
    manifest = json.loads((world["folder"] / "manifest.json").read_text())
    assert all(step["recorded"] for step in manifest["steps"])
    assert manifest["calls"]["generate"] == 4 and manifest["calls"]["decide"] > 0
    calls = (len(fake.decide_calls), len(fake.generate_calls))

    result = replay(world, workdir=world["tmp"] / "kept")
    assert result.ok and statuses(result) == statuses(recorded)
    assert [s.expect for s in result.steps] == [s.expect for s in recorded.steps]
    assert (len(fake.decide_calls), len(fake.generate_calls)) == calls  # nothing new was asked
    assert (world["tmp"] / "kept" / "memory.rl").exists()

    by_key = {step.key: step for step in result.steps}
    first, second = by_key["first"].expect, by_key["paraphrase"].expect
    assert (first["path"], first["trust"], first["template"]) == ("writer", "medium", True)
    assert (second["path"], second["reused"]) == ("registry", True)
    assert second["params"]["team"] == "Site Reliability" and second["rows"]
    ambiguous = by_key["ambiguous"].expect
    assert len(ambiguous["candidates"]) == 2
    assert ambiguous["resolved"]["trust"] == "high" and ambiguous["again"]["path"] == "registry"
    taught = by_key["teach"].expect
    assert taught["handed_back"] and taught["writer_calls"] == 0 and taught["ran"]["rows"]
    assert taught["remembered"] == {"served": True, "trust": "medium"}
    assert (taught["again"]["path"], taught["again"]["reused"]) == ("registry", True)
    assert taught["again"]["rows"] == taught["ran"]["rows"]
    assert by_key["unanswerable"].expect["writer_calls"] == 0
    compound = by_key["compound"].expect
    assert [s["reused"] for s in compound["steps"]] == [True, True]
    assert compound["again_calls"] == [0, 0]
    why = by_key["why"].expect
    assert "Employee.role" in why["schema_elements"] and why["plans"] == 1
    assert ["agreement", f"agreement:{OPUS}+claude-haiku-5-5"] in why["evidence"]
    drift = by_key["drift"].expect
    assert drift["renames"] == [["Employee.role", "Employee.job_title", 1.0]]
    assert len(drift["demoted"]) == 1 and drift["after"]["status"] == "refused"
    fixed = by_key["correct"].expect
    assert (fixed["old"], fixed["new"]) == ("Identity", "Customer Success")
    assert fixed["affected"] == 2 and fixed["plans"] == 2
    assert all(r["params"]["team"] == "Customer Success" for r in fixed["recomputed"])
    assert by_key["totals"].expect["diverged"] == 0
    text = "\n".join(by_key["paraphrase"].lines + by_key["totals"].lines)
    assert "side by side" in text and "first ask" in text and "asked again" in text


def test_writer_steps_that_could_not_be_recorded_say_so(world, capsys):
    recorded, _ = record(world, generator=Blocked())
    # drift still runs: the rename is detected; with no template stored, none is demoted
    waiting = {"first", "paraphrase", "ambiguous", "compound", "why", "correct"}
    assert {s.key for s in recorded.steps if s.status != OK} == waiting
    manifest = json.loads((world["folder"] / "manifest.json").read_text())
    first = next(s for s in manifest["steps"] if s["key"] == "first")
    assert not first["recorded"] and first["expect"] == {}
    assert "Anthropic is not accepting calls" in first["reason"]
    assert (world["folder"] / "generations.jsonl").read_text() == ""  # nothing made up

    result = replay(world)
    assert not result.ok
    assert {s.key for s in result.steps if s.status == NOT_RECORDED} == waiting
    assert statuses(result)["unanswerable"] == OK and statuses(result)["setup"] == OK

    code = main(["demo", "run", "--recording", str(world["folder"]), "--store",
                 str(world["store"])])  # fmt: skip
    captured = capsys.readouterr()
    assert code != 0
    assert captured.out.count("not recorded yet") == len(waiting)
    assert "answered by two query writers" not in captured.out
    assert "demo incomplete: 6 of 11 steps" in captured.err
    state = recording.recording_state(world["folder"], load_script(world["script"]))
    assert state["present"] and not state["complete"] and set(state["not_recorded"]) == waiting


def test_replay_fails_loudly_when_the_recording_lacks_a_recorded_call(world, capsys):
    record(world)
    (world["folder"] / "generations.jsonl").write_text("")
    result = replay(world)
    assert statuses(result)["first"] == DIVERGED and not result.ok
    assert "recorded as complete" in result.steps[1].detail
    code = main(["demo", "run", "--recording", str(world["folder"]), "--store",
                 str(world["store"]), "--json"])  # fmt: skip
    captured = capsys.readouterr()
    assert code != 0 and "demo incomplete" in captured.err
    assert json.loads(captured.out)["ok"] is False


def test_replay_fails_loudly_when_a_result_differs_from_the_recorded_one(world):
    record(world)
    path = world["folder"] / "manifest.json"
    manifest = json.loads(path.read_text())
    step = next(s for s in manifest["steps"] if s["key"] == "paraphrase")
    step["expect"]["rows"][0][1] += 1
    path.write_text(json.dumps(manifest))
    result = replay(world)
    assert statuses(result)["paraphrase"] == DIVERGED
    assert "rows" in next(s for s in result.steps if s.key == "paraphrase").detail
    assert statuses(result)["first"] == OK


def test_a_recording_made_with_another_script_is_refused(world):
    record(world)
    changed = dict(SCRIPT, unanswerable="What is the salary of the newest hire?")
    world["script"].write_text(json.dumps(changed))
    with pytest.raises(ConfigError, match="another script"):
        replay(world)
    state = recording.recording_state(world["folder"], load_script(world["script"]))
    assert state["stale"] and not state["complete"]


def test_the_question_can_be_rewritten_after_the_schema_change(world):
    script = dict(SCRIPT, drift=dict(SCRIPT["drift"], rewrite=True))
    world["script"].write_text(json.dumps(script))
    recorded, _ = record(world)
    drift = next(s for s in recorded.steps if s.key == "drift")
    assert drift.status == OK
    assert "job_title" in drift.expect["rewrite"]["query"] and drift.expect["rewrite"]["rows"]
    assert replay(world).ok


def test_live_mode_names_the_missing_key_in_one_line(world, capsys, monkeypatch):
    arguments = ["demo", "run", "--mode", "live", "--recording", str(world["folder"]),
                 "--store", str(world["store"])]  # fmt: skip
    assert main(arguments) == 2
    err = capsys.readouterr().err
    assert "not set: OPENROUTER_API_KEY and ANTHROPIC_API_KEY" in err and err.count("\n") == 1
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-value-1")
    assert main(arguments) == 2
    err = capsys.readouterr().err
    assert "not set: ANTHROPIC_API_KEY." in err and "test-value-1" not in err
    assert main(["demo", "record", *arguments[4:]]) == 2
    assert "not set: ANTHROPIC_API_KEY." in capsys.readouterr().err


def test_live_mode_reports_what_its_calls_cost(world, monkeypatch):
    class Priced(FakeProvider):
        def decide(self, state, questions):
            return dataclasses.replace(super().decide(state, questions), cost_usd=0.001)

        def generate(self, prompt, schema):
            return dataclasses.replace(super().generate(prompt, schema), cost_usd=0.01)

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-value-1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value-2")
    fake = Priced(decide, write)
    monkeypatch.setattr(recording, "build_provider", lambda settings: RoutedProvider(fake, fake))
    result = recording.run_live(world["script"], world["store"], load_settings())
    assert result.ok
    assert result.spent_usd > 0.01  # at least one writer call and some decisions were paid
    assert result.as_dict()["spent_usd"] == result.spent_usd


def test_dry_run_and_missing_pieces_write_nothing(world, capsys):
    before = sorted(p.name for p in world["tmp"].rglob("*"))
    for command in ("run", "record"):
        assert main(["demo", command, "--dry-run", "--recording", str(world["folder"]),
                     "--store", str(world["store"])]) == 0  # fmt: skip
        assert "no model calls, nothing written" in capsys.readouterr().out
    assert sorted(p.name for p in world["tmp"].rglob("*")) == before
    assert main(["demo", "run", "--recording", str(world["folder"]), "--store",
                 str(world["tmp"] / "none.rl")]) == 2  # fmt: skip
    assert "shuttle demo setup" in capsys.readouterr().err
    assert main(["demo", "run", "--recording", str(world["folder"]), "--store",
                 str(world["store"])]) == 2  # fmt: skip
    assert "no recorded demo run" in capsys.readouterr().err


def test_doctor_reports_keys_by_name_and_the_state_of_the_demo(world, capsys, monkeypatch):
    data = world["tmp"] / "data"
    data.mkdir()
    shipped = Path(__file__).resolve().parents[1] / "data" / "company-small.jsonl.gz"
    shutil.copyfile(shipped, data / "company-small.jsonl.gz")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-value-2")
    assert main(["doctor", "--data", str(data)]) == 0
    text = capsys.readouterr().out
    assert "OPENROUTER_API_KEY: set" in text and "ANTHROPIC_API_KEY: not set" in text
    assert "test-value-2" not in text
    assert "try        not ready: add ANTHROPIC_API_KEY to .env" in text
    assert "MISSING" not in text and "recording" in text
    assert "demo store" in text and "not built (optional)" in text
    assert "optional   the keyless recording; `shuttle try` does not need it" in text
    assert "not built (optional; only for the keyless recording)" in text
    assert main(["doctor", "--data", str(data), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["keys"] == {"OPENROUTER_API_KEY": True, "ANTHROPIC_API_KEY": False}
    assert report["demo"]["store_exists"] is False
    assert report["demo"]["recording"]["present"] is False
    assert report["try"] == {"ready": False, "missing": ["ANTHROPIC_API_KEY"]}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value-1")
    assert main(["doctor", "--data", str(data)]) == 0
    text = capsys.readouterr().out
    assert "try        ready: `uv run shuttle try --web`" in text and "test-value-1" not in text


def test_the_committed_recording_replays_on_the_committed_graph(tmp_path):
    """Every step the shipped manifest marks as recorded must replay exactly; a step it marks
    as not recorded must say so. After a change to a prompt, a decision state or the script,
    record again (`shuttle demo record`)."""
    data = Path(__file__).resolve().parents[1] / "data"
    store = tmp_path / "company.rl"
    setup(data, store)
    folder = data / "demo"
    manifest = recording.read_manifest(folder)
    result = recording.run_replay(folder / "script.json", folder, store)
    for step, known in zip(result.steps, manifest["steps"], strict=True):
        assert step.status == (OK if known["recorded"] else NOT_RECORDED), (step.key, step.detail)
    state = recording.recording_state(folder, load_script(folder / "script.json"))
    assert not state["stale"] and state["size_bytes"] < 200_000
