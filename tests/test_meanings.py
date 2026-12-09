"""Field meanings: profiling, drafting, use, correction, staleness. FakeProvider; tmp_path."""

import json
from pathlib import Path

import relate

from shuttle.cli import main
from shuttle.contracts import DRAFTED_NOTE, Ambiguous, PropertyInfo
from shuttle.demo import cryptic
from shuttle.demo.cryptic_build import build_twin
from shuttle.graph import TemplateStore, provenance
from shuttle.graph.drift import check_drift
from shuttle.graph.meanings import MeaningStore
from shuttle.meanings.describe import batches, describe
from shuttle.meanings.model import MeaningDraft, Use, fingerprint
from shuttle.meanings.profile import property_profile, value_format
from shuttle.meanings.prompt import INSTRUCTIONS, parse_output
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, ask, open_graph, resolve, with_ledger_notes
from shuttle.providers import FakeProvider
from tests.conftest import build

OPUS = "claude-opus-5-5"
SETTINGS = AskSettings(writer=WriterSettings())
ERP = [
    """CREATE (a:CUST_MST {cid: 'CUS-001', nm: 'Acme Ltd', stat_cd: 'A', amt_1: 1200.0}),
              (b:CUST_MST {cid: 'CUS-002', nm: 'Bolt Inc', stat_cd: 'A', amt_1: 800.0}),
              (c:CUST_MST {cid: 'CUS-003', nm: 'Crane Co', stat_cd: 'C', amt_1: 0.0,
                           term_dt: date('2025-03-01')}),
              (d:CUST_MST {cid: 'CUS-004', nm: 'Delta Plc', stat_cd: 'C', amt_1: 0.0,
                           term_dt: date('2025-04-11')}),
              (e:EMP {eid: 'EMP-1', nm: 'Ada Park'}),
              (a)-[:OWNR]->(e), (b)-[:OWNR]->(e), (c)-[:OWNR]->(e)""",
]
MEANINGS = {
    "CUST_MST": "a customer company",
    "CUST_MST.cid": "the customer's id",
    "CUST_MST.nm": "the customer's company name",
    "CUST_MST.stat_cd": "the customer's account status",
    "CUST_MST.amt_1": "the customer's annual recurring revenue",
    "CUST_MST.term_dt": "the date the customer churned",
    "EMP": "an employee",
    "EMP.eid": "the employee's id",
    "EMP.nm": "the employee's name",
    "OWNR": "the employee who manages the customer's account",
}
CODES = {"CUST_MST.stat_cd": {"A": "active", "C": "churned", "Z": "not a stored value"}}
ACTIVE_1 = "MATCH (c:CUST_MST) WHERE c.stat_cd = $status RETURN c.nm AS name ORDER BY name"
ACTIVE_2 = "MATCH (x:CUST_MST {stat_cd: $s}) RETURN x.nm AS customer ORDER BY customer"
QUESTION = "Which customers are active?"


def describer(prompt):
    """Answers a describer prompt for exactly the elements it lists."""
    listed = prompt.content.split("Elements to describe:\n")[1].splitlines()
    names = [line[2:] for line in listed if line.startswith("- ")]
    return {
        "elements": [
            {
                "name": name,
                "meaning": MEANINGS[name],
                "confidence": "medium",
                "because": "the stored values",
                "values": [
                    {"value": value, "meaning": text, "confidence": "high"}
                    for value, text in CODES.get(name, {}).items()
                ],
            }
            for name in names
        ]
    }


def writer_out(cypher, **params):
    return {
        "answerable": True, "reading": "I read this as the active customers.", "missing": "",
        "cypher": cypher,
        "params": [{"name": k, "value": v, "type": "string"} for k, v in params.items()],
    }  # fmt: skip


def provider():
    def generate(prompt):
        if prompt.stable.startswith(INSTRUCTIONS):
            return describer(prompt)
        return writer_out(ACTIVE_1, status="A") if prompt.model == OPUS else writer_out(
            ACTIVE_2, s="A"
        )  # fmt: skip

    def decide(state, question):
        return 0.9 if question.id == "answerable" else None

    return FakeProvider(decide, generate)


def erp(tmp_path):
    return open_graph(build(tmp_path / "erp.rl", ERP))


# --------------------------------------------------------------------------- profile


def test_value_formats():
    assert value_format(["a@x.io", "b@y.com"]) == "e-mail addresses"
    assert value_format(["2025-01-02", "2024-12-31"]) == "dates"
    assert value_format(["CUS-001", "CUS-002"]).startswith("identifiers with prefix CUS")
    assert value_format([10.5, 3.25]).endswith("(money-like)")
    assert value_format(["A", "C"]) == "short codes"


def test_profile_of_a_coded_property_says_what_differs_between_its_values():
    rows = [
        {"stat_cd": "A", "amt_1": 1200.0},
        {"stat_cd": "A", "amt_1": 800.0},
        {"stat_cd": "C", "amt_1": 0.0, "term_dt": "2025-03-01"},
        {"stat_cd": "C", "amt_1": 0.0, "term_dt": "2025-04-11"},
    ]
    profile = property_profile("stat_cd", "STRING", rows, ["stat_cd", "amt_1", "term_dt"])
    assert profile.values == ("A", "C")
    assert '"A" 2 (50%)' in profile.text and "short codes" in profile.text
    assert 'term_dt is filled for "A" 0%, "C" 100%' in profile.text
    assert 'mean amt_1 is "A" 1000, "C" 0' in profile.text
    missing = property_profile("term_dt", "DATE", rows)
    assert "missing on 50% of 4" in missing.text


def test_fingerprint_only_for_small_value_sets():
    assert fingerprint(["A", "C"]) == fingerprint(["C", "A", "A"]) != fingerprint(["A", "X"])
    assert fingerprint([str(i) for i in range(40)]) == ""
    assert fingerprint([True]) == fingerprint(["true"])


def test_parse_output_keeps_only_what_was_asked():
    wanted = {"T.a": ("property", "evidence", "fp")}
    data = {
        "elements": [
            {"name": "T.a", "meaning": " the  thing ", "confidence": "high", "because": "x",
             "values": [{"value": "1", "meaning": "one", "confidence": "bogus"}]},
            {"name": "T.other", "meaning": "ignore me", "confidence": "high", "because": ""},
            {"name": "T.a", "meaning": "a second time", "confidence": "low", "because": ""},
        ]
    }  # fmt: skip
    drafts = parse_output(data, wanted)
    assert [(d.name, d.value, d.text, d.confidence) for d in drafts] == [
        ("T.a", "", "the thing", 0.9),
        ("T.a", "1", "one", 0.3),
    ]
    assert parse_output(None, wanted) == []


# --------------------------------------------------------------------------- describe


def test_describe_dry_run_makes_no_call_and_no_write(tmp_path, ledger):
    fake = provider()
    result = describe(erp(tmp_path), None, None, dry_run=True)
    assert (result.dry_run, result.elements, result.calls) == (True, 10, 1)
    assert fake.generate_calls == [] and MeaningStore(ledger.conn).list("erp") == ()


def test_describe_stores_meanings_with_evidence_and_feeds_the_schema_text(tmp_path, ledger):
    graph, fake = erp(tmp_path), provider()
    before = graph.schema.describe()
    assert DRAFTED_NOTE not in before
    result = describe(graph, ledger, fake, model=OPUS)
    assert (result.elements, result.calls, result.missing) == (10, 1, ())
    assert result.stored == 12  # ten elements and the two stored codes; "Z" is not a value
    prompt = fake.generate_calls[0][0]
    assert prompt.stable.startswith(INSTRUCTIONS) and before in prompt.stable
    assert "identifiers with prefix CUS" in prompt.content

    store = MeaningStore(ledger.conn)
    status = store.get("erp", "CUST_MST.stat_cd")
    assert (status.text, status.source, status.model) == (
        MEANINGS["CUST_MST.stat_cd"], "drafted", OPUS,
    )  # fmt: skip
    assert status.evidence[0].kind == "profile" and status.evidence[0].note == "the stored values"
    assert store.get("erp", "CUST_MST.stat_cd", "C").text == "churned"
    assert store.get("erp", "CUST_MST.stat_cd", "Z") is None

    described = with_ledger_notes(graph, ledger).schema
    text = described.describe()
    assert "the customer's annual recurring revenue" in text
    assert '"A" = active, "C" = churned' in text
    assert text.endswith(DRAFTED_NOTE) and described.compact().endswith(DRAFTED_NOTE)
    assert described.node("CUST_MST").property("stat_cd").value_note("A") == "active"
    assert "the employee who manages" in described.compact()

    # asked again: the recorded call is reused, nothing new is paid for
    again = describe(graph, ledger, fake, model=OPUS)
    assert len(fake.generate_calls) == 1 and again.stored == 12
    assert status.text in store.get("erp", "CUST_MST.stat_cd").replaces


def test_a_person_note_and_a_correction_outrank_a_draft(tmp_path, ledger):
    graph = erp(tmp_path)
    describe(graph, ledger, provider(), model=OPUS)
    ledger.set_schema_note("erp", "property", "CUST_MST.nm", "trading name, as on the contract")
    store = MeaningStore(ledger.conn)
    out = store.correct("erp", "property", "CUST_MST.amt_1", "monthly fee in USD", by="ops")
    assert out["replaced"] == MEANINGS["CUST_MST.amt_1"] and out["demoted"] == []
    notes = ledger.schema_notes("erp")
    assert notes.properties["CUST_MST.nm"] == "trading name, as on the contract"
    assert notes.properties["CUST_MST.amt_1"] == "monthly fee in USD"
    stored = store.draft(
        "erp", [MeaningDraft("property", "CUST_MST.amt_1", "a redraft")], model="m"
    )
    assert stored == 0 and store.get("erp", "CUST_MST.amt_1").source == "corrected"
    assert store.get("erp", "CUST_MST.amt_1").replaces == (MEANINGS["CUST_MST.amt_1"],)


def test_value_note_reaches_the_slot_options():
    from shuttle.contracts import ParameterSpec, SchemaSummary
    from shuttle.registry.match import RegistrySettings, _options

    info = PropertyInfo("stat_cd", "STRING", ("A", "C"), True, value_notes=(("C", "churned"),))
    spec = ParameterSpec("status", "STRING", "CUST_MST", "stat_cd", example="A")
    options = _options("churned customers", spec, info, SchemaSummary("g"), lambda *a: [],
                       RegistrySettings())  # fmt: skip
    assert ("C", "a stored value, meaning: churned", "C") in options
    assert ("A", "a stored value", "A") in options


# --------------------------------------------------------------------------- use


def test_agreement_is_recorded_as_usage_and_shown_only_after_a_refresh(tmp_path, ledger):
    graph, fake = erp(tmp_path), provider()
    describe(graph, ledger, fake, model=OPUS)
    answer = ask(QUESTION, graph, ledger, fake, SETTINGS)
    assert answer.rows.rows == (("Acme Ltd",), ("Bolt Inc",)) and answer.template_id
    store = MeaningStore(ledger.conn)
    status = store.get("erp", "CUST_MST.stat_cd")
    assert status.uses == 1 and status.confidence > 0.6 + 0.04
    usage = [e for e in status.evidence if e.kind == "usage"]
    assert usage[0].template_id == answer.template_id and QUESTION in usage[0].note
    assert usage[0].note.startswith("filter = A")
    assert store.get("erp", "CUST_MST.stat_cd", "A").uses == 1  # the coded value it compared
    assert store.get("erp", "CUST_MST.stat_cd", "C").uses == 0
    assert store.get("erp", "CUST_MST.amt_1").uses == 0  # not used by the query

    # prompts do not change until the usage is consolidated
    assert "approved quer" not in ledger.schema_notes("erp").properties["CUST_MST.stat_cd"]
    assert store.pending("erp") > 0 and store.consolidate("erp") > 0
    shown = ledger.schema_notes("erp").properties["CUST_MST.stat_cd"]
    assert f'[used in 1 approved query, e.g. for "{QUESTION}"]' in shown
    assert store.pending("erp") == 0

    trail = provenance.why(ledger.conn, answer.answer_id)
    read = {(m["name"], m["value"]): m for m in trail["meanings"]}
    assert read[("CUST_MST.stat_cd", "")]["text"] == MEANINGS["CUST_MST.stat_cd"]
    assert any(reason.startswith("usage: ") for reason in read[("CUST_MST.stat_cd", "")]["because"])


def test_no_meanings_recorded_means_nothing_is_learned_or_shown(tmp_path, ledger):
    graph, fake = erp(tmp_path), provider()
    before = graph.schema.describe()
    answer = ask(QUESTION, graph, ledger, fake, SETTINGS)
    assert answer.template_id and MeaningStore(ledger.conn).list("erp") == ()
    assert with_ledger_notes(graph, ledger).schema.describe() == before
    assert provenance.why(ledger.conn, answer.answer_id)["meanings"] == []


def test_correcting_a_meaning_demotes_the_templates_that_used_the_element(tmp_path, ledger):
    graph, fake = erp(tmp_path), provider()
    describe(graph, ledger, fake, model=OPUS)
    answer = ask(QUESTION, graph, ledger, fake, SETTINGS)
    store, templates = MeaningStore(ledger.conn), TemplateStore(ledger.conn)
    kept = store.correct("erp", "property", "CUST_MST.amt_1", "monthly fee")  # not used by it
    assert kept["demoted"] == [] and templates.get(answer.template_id).trust == "medium"
    out = store.correct("erp", "property", "CUST_MST.stat_cd", "billing state", value="A",
                        by="ops", note="A is 'in arrears'")  # fmt: skip
    assert out["replaced"] == "active"
    assert [row["template"] for row in out["demoted"]] == [answer.template_id]
    record = templates.get(answer.template_id)
    assert record.trust == "low" and record.evidence[-1].by == "meaning-correction"
    assert templates.list("erp", include_proposed=False) == ()
    current = store.get("erp", "CUST_MST.stat_cd", "A")
    assert (current.text, current.source, current.by, current.confidence) == (
        "billing state", "corrected", "ops", 1.0,
    )  # fmt: skip
    assert current.evidence[0].note == "A is 'in arrears'"


def test_uses_of_an_element_without_a_meaning_are_skipped(ledger):
    store = MeaningStore(ledger.conn)
    assert store.record_uses("g", [Use("Nope.x", "returned")], template_id="", question="q",
                             by="b", kind="usage") == 0  # fmt: skip


def test_describe_asks_again_for_elements_an_answer_left_out(tmp_path, ledger):
    def lazy(prompt):
        full = describer(prompt)
        return full if "left these" in prompt.content else {"elements": full["elements"][:1]}

    fake = FakeProvider(None, lazy)
    result = describe(erp(tmp_path), ledger, fake, model=OPUS)
    assert (result.calls, result.missing, result.stored) == (2, (), 12)
    assert "Return exactly 9 entries" in fake.generate_calls[1][0].content


# --------------------------------------------------------------------------- definitions


def test_what_rests_on_a_definition_and_who_set_it_is_one_query(tmp_path, ledger):
    graph, fake = erp(tmp_path), provider()
    describe(graph, ledger, fake, model=OPUS)
    answer = ask(QUESTION, graph, ledger, fake, SETTINGS)
    store = MeaningStore(ledger.conn)
    first = store.define("erp", "active customer", "a customer with status A", by="dana",
                         reads=["CUST_MST.stat_cd", "CUST_MST.nope"])  # fmt: skip
    assert first["reads"] == ["CUST_MST.stat_cd"] and first["unknown"] == ["CUST_MST.nope"]
    store.define("erp", "Active customer", "status A and revenue above zero", by="lee",
                 reads=["CUST_MST.stat_cd", "CUST_MST.amt_1"], note="finance")  # fmt: skip
    found = store.rests_on("erp", "Active customer")
    assert (found["kind"], found["set_by"], found["text"]) == (
        "term", "lee", "status A and revenue above zero",
    )  # fmt: skip
    assert found["reads"] == ["CUST_MST.amt_1", "CUST_MST.stat_cd"]
    assert [t["template"] for t in found["templates"]] == [answer.template_id]
    assert [(o["text"], o["set_by"]) for o in found["replaced"]] == [
        ("a customer with status A", "dana")
    ]
    # a field's meaning is a definition too: set by the describer, relied on by the template
    field = store.rests_on("erp", "CUST_MST.stat_cd")
    assert (field["set_by"], field["source"]) == (OPUS, "drafted")
    assert [t["template"] for t in field["templates"]] == [answer.template_id]
    assert store.rests_on("erp", "CUST_MST.amt_1")["templates"] == []
    assert store.rests_on("erp", "no such term") is None
    # the term reaches the writers' schema text as a quoted description
    text = with_ledger_notes(graph, ledger).schema.describe()
    assert '- "Active customer": status A and revenue above zero' in text


def test_a_named_callers_choice_becomes_a_definition(tmp_path, ledger):
    graph = erp(tmp_path)
    other = "MATCH (c:CUST_MST) WHERE c.amt_1 > 0 RETURN c.nm AS name ORDER BY name LIMIT 1"

    def generate(prompt):
        if prompt.model == OPUS:
            return writer_out(ACTIVE_1, status="A")
        return {**writer_out(other), "reading": "I read active as paying."}

    fake = FakeProvider(lambda state, q: 0.9 if q.id == "answerable" else None, generate)
    asked = ask(QUESTION, graph, ledger, fake, SETTINGS)
    assert isinstance(asked, Ambiguous)
    store = MeaningStore(ledger.conn)
    assert store.list("erp") == ()
    answer = resolve(asked.answer_id, "1", graph, ledger, SETTINGS, by="dana", note="CS view")
    found = store.rests_on("erp", QUESTION)
    assert (found["kind"], found["set_by"]) == ("reading", "dana")
    assert found["text"] == "I read this as the active customers."
    assert "CUST_MST.stat_cd" in found["reads"]
    assert answer.template_id in [t["template"] for t in found["templates"]]


# --------------------------------------------------------------------------- staleness


def test_drift_marks_a_meaning_stale_when_the_stored_values_change(tmp_path, ledger):
    graph = erp(tmp_path)
    describe(graph, ledger, provider(), model=OPUS)
    assert check_drift(graph.conn, ledger.conn, "erp").stale_meanings == ()
    graph.conn.close()
    conn = relate.connect(database=str(tmp_path / "erp.rl"))
    conn.execute("MATCH (c:CUST_MST {cid: 'CUS-002'}) SET c.stat_cd = 'H'")
    conn.close()
    graph = open_graph(tmp_path / "erp.rl")
    dry = check_drift(graph.conn, ledger.conn, "erp", dry_run=True)
    assert "CUST_MST.stat_cd" in dry.stale_meanings and not dry.changed
    store = MeaningStore(ledger.conn)
    assert not store.get("erp", "CUST_MST.stat_cd").stale  # a dry run marks nothing
    report = check_drift(graph.conn, ledger.conn, "erp")
    assert set(report.stale_meanings) == {
        "CUST_MST.stat_cd", "CUST_MST.stat_cd = A", "CUST_MST.stat_cd = C",
    }  # fmt: skip
    status = store.get("erp", "CUST_MST.stat_cd")
    assert status.stale and status.evidence[-1].kind == "profile-changed"
    assert "may be out of date" in ledger.schema_notes("erp").properties["CUST_MST.stat_cd"]
    assert not store.get("erp", "CUST_MST.nm").stale
    assert check_drift(graph.conn, ledger.conn, "erp").stale_meanings == ()  # marked once


# --------------------------------------------------------------------------- CLI and twin


def test_cli_describe_dry_run_and_meanings(tmp_path, capsys):
    store = build(tmp_path / "erp.rl", ERP)
    ledger_path = tmp_path / "memory.rl"
    assert main(["describe", "--store", str(store), "--ledger", str(ledger_path), "--dry-run"]) == 0
    assert "10 schema elements of erp in 1 calls" in capsys.readouterr().out
    assert not ledger_path.exists()


def test_batches_cover_every_element_once(tmp_path):
    plan = batches(erp(tmp_path), per_call=1)
    names = [name for batch in plan for name in batch.wanted]
    assert len(plan) == 2 and sorted(names) == sorted(MEANINGS)
    assert plan[0].values == {"CUST_MST.stat_cd": frozenset({"A", "C"})}
    assert "(:CUST_MST)-[:OWNR]->(:EMP): 3 relationships; 3 of 4 CUST_MST" in plan[0].evidence


def test_cryptic_twin_keeps_every_gold_result_and_no_original_name(tmp_path):
    data = Path(__file__).parents[1] / "data"
    result = build_twin(tmp_path / "twin", data, scale="tiny")
    assert result.differing == () and result.questions > 0
    graph = open_graph(tmp_path / "twin" / "erp.rl")
    labels = {n.label for n in graph.schema.nodes}
    assert labels == set(cryptic.LABELS.values()) and not labels & set(cryptic.LABELS)
    types = {r.type for r in graph.schema.relationships}
    assert types <= set(cryptic.RELATIONSHIPS.values())
    status = graph.schema.node("CUST_MST").property("stat_cd")
    assert set(status.values) <= {"A", "C", "T"}
    question = json.loads((tmp_path / "twin" / "questions.jsonl").read_text().splitlines()[0])
    assert "CUST_MST" in question["cypher"] and "Customer" not in question["cypher"]
    key = json.loads((tmp_path / "twin" / "key" / "answer-key.json").read_text())
    assert key["labels"]["CUST_MST"]["original"] == "Customer"
    again = build_twin(tmp_path / "twin2", data, scale="tiny")
    assert (again.nodes, again.relationships) == (result.nodes, result.relationships)
    assert (tmp_path / "twin2" / "questions.jsonl").read_bytes() == (
        tmp_path / "twin" / "questions.jsonl"
    ).read_bytes()
