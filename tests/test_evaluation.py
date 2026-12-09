"""Scoring rules and the evaluation loop. FakeProvider only."""

import json

from shuttle.contracts import QueryRows
from shuttle.evaluation import (
    Item,
    Result,
    cell_equal,
    evaluate,
    is_ordered,
    lenient_rows,
    load_items,
    plan,
    recorded_generator,
    required_rows,
    same_rows,
    seed_registry,
    summarise,
)
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider


def rows(columns, *values):
    return QueryRows(tuple(columns), tuple(tuple(v) for v in values))


def test_results_are_compared_by_value_not_by_column_name_or_query_text():
    gold = rows(["name", "n"], ["a", 1], ["b", 2.0])
    assert same_rows(gold, rows(["x", "y"], ["b", 2], ["a", 1]), ordered=False)
    assert same_rows(gold, rows(["n", "name"], [1, "a"], [2, "b"]), ordered=True)
    assert not same_rows(gold, rows(["x", "y"], ["b", 2], ["a", 1]), ordered=True)
    assert not same_rows(gold, rows(["x", "y"], ["a", 1], ["b", 3]), ordered=False)
    assert not same_rows(gold, rows(["x"], ["a"], ["b"]), ordered=False)
    assert not same_rows(gold, rows(["x", "y"], ["a", 1]), ordered=False)
    assert is_ordered("MATCH (n) RETURN n order  by n.x") and not is_ordered("MATCH (n) RETURN n")


def test_lenient_accepts_a_projection_of_either_side():
    gold = rows(["name", "n"], ["a", 1], ["b", 2])
    assert lenient_rows(gold, rows(["x"], ["a"], ["b"]))
    assert lenient_rows(rows(["x"], ["a"], ["b"]), gold)
    assert not lenient_rows(gold, rows(["x"], ["a"], ["c"]))


def items(n_shapes=10, per_shape=3):
    return [
        Item(f"q{s}-{i}", f"question {s} {i}", "MATCH (n) RETURN n", {}, True, f"shape{s}")
        for s in range(n_shapes)
        for i in range(per_shape)
    ] + [Item(f"u{i}", f"unanswerable {i}", "", {}, False, f"u{i}") for i in range(4)]


def test_plan_splits_by_shape_and_never_evaluates_what_it_registers():
    dev = plan(items(), split="dev")
    test = plan(items(), split="test")
    shapes = lambda p: {i.shape for i in (*p.evaluate, *p.register)}  # noqa: E731
    assert shapes(dev) and shapes(test) and not shapes(dev) & shapes(test)
    assert len(shapes(dev)) + len(shapes(test)) == 14
    for chosen in (dev, test):
        registered = {i.id for i in chosen.register}
        assert registered and not registered & {i.id for i in chosen.evaluate}
        assert not {i.shape for i in chosen.register} & chosen.held_out_shapes
        assert all(i.answerable for i in chosen.register)
    assert plan(items(), split="test") == test  # deterministic
    everything = plan(items(), register="none")
    assert len(everything.evaluate) == 34 and everything.register == ()
    sampled = plan(items(), register="others:5", sample=6)
    assert len(sampled.evaluate) == 6 and len(sampled.register) == 5
    assert not {i.id for i in sampled.evaluate} & {i.id for i in sampled.register}


def test_load_items_skips_failed_gold_and_unescapes_newlines(tmp_path):
    path = tmp_path / "q.jsonl"
    lines = [
        {"question": "a", "cypher": "MATCH (n)\\nRETURN n", "status": "ok"},
        {"question": "b", "cypher": "BROKEN", "status": "error"},
        {"id": "Q3", "shape_id": "s", "question": "c", "cypher": "", "answerable": False},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines))
    loaded = load_items(path)
    assert [(i.id, i.shape, i.answerable) for i in loaded] == [("1", "1", True), ("Q3", "s", False)]
    assert loaded[0].cypher == "MATCH (n) RETURN n"


GOLD = "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) RETURN m.title AS title"


def test_evaluate_scores_registry_generator_and_refusals(movies_path, ledger, tmp_path):
    graph = open_graph(movies_path)
    seed = [Item("s1", "Which movies did Keanu Reeves act in?", GOLD, {"name": "Keanu Reeves"},
                 True, "by_actor")]  # fmt: skip
    questions = [
        Item("e1", "Carrie-Anne Moss films?", GOLD, {"name": "Carrie-Anne Moss"}, True, "by_actor"),
        Item("e2", "Lana Wachowski films?", GOLD, {"name": "Keanu Reeves"}, True, "by_actor"),
        Item("e3", "Who directed The Matrix?",
             "MATCH (p:Person)-[:DIRECTED]->(:Movie {title: 'The Matrix'}) RETURN p.name",
             {}, True, "director"),
        Item("e4", "What is the box office of Speed?", "", {}, False, "u1"),
        Item("e5", "Which movies are long?", "MATCH (m:Movie RETURN", {}, True, "x"),
    ]  # fmt: skip
    run = seed_registry(graph, ledger, seed, literals=False)
    assert run.registered == 1 and run.registration_errors == []
    template = run.templates["by_actor"]
    recorded = tmp_path / "generated.jsonl"
    recorded.write_text(
        json.dumps(
            {
                "question": "Who directed The Matrix?",
                "cypher": "MATCH (p:Person)-[:DIRECTED]->(:Movie {title: $t}) RETURN p.name",
                "params": {"t": "The Matrix"},
            }
        )
    )

    def script(state, question):
        if question.id == "template":
            return template if "films?" in state else "none"
        return "Carrie-Anne Moss" if "Carrie-Anne" in state else "Lana Wachowski"

    run = evaluate(
        graph, ledger, FakeProvider(script), questions, AskSettings(), run=run,
        generator=recorded_generator(recorded),
    )  # fmt: skip
    by_id = {r.item.id: r for r in run.results}
    assert (by_id["e1"].status, by_id["e1"].path, by_id["e1"].exact) == (
        "answered",
        "registry",
        True,
    )
    assert by_id["e1"].template_chosen == by_id["e1"].template_expected == template
    assert by_id["e2"].status == "answered" and not by_id["e2"].exact  # silently wrong
    assert (by_id["e3"].path, by_id["e3"].exact) == ("generated", True)
    assert (by_id["e4"].status, by_id["e4"].reason) == ("refused", "not_approved")
    assert "e5" not in by_id and len(run.skipped_gold) == 1  # its gold query does not run

    summary = summarise(run.results)
    assert summary["n"] == 4 and summary["answerable"] == 3
    # the refused unanswerable question (e4) counts as correct: 2 right answers + 1 refusal
    assert summary["coverage_answered"] == 0.75 and summary["accuracy_correct"] == 0.75
    assert summary["precision_of_answered"] == 2 / 3 and summary["accuracy_of_answerable"] == 2 / 3
    assert summary["headline"]["unresolved"] == 0.75
    assert summary["silent_wrong"] == 0.25 and summary["refusal"] == 0.25
    assert summary["refused_unanswerable"] == 1 and summary["registry_hit_share"] == 0.5
    assert summary["paths"] == {"generated": 1, "refused": 1, "registry": 2}
    assert summarise([]) == {"n": 0}


def test_required_columns_scorer_matches_asked_for_columns_by_value():
    gold = rows(["id", "name", "arr"], ["C1", "Acme", 10.0], ["C2", "Bolt", 20.0])
    # the answer leaves out the id, renames the columns and adds one: still right
    got = rows(["customer", "total", "region"], ["Bolt", 20, "EMEA"], ["Acme", 10, "NA"])
    assert required_rows(gold, got, ("name", "arr"), "Which customers have ARR?") is True
    assert not same_rows(gold, got, ordered=False)  # exact would call it wrong
    wrong = rows(["customer", "total"], ["Bolt", 21], ["Acme", 10])
    assert required_rows(gold, wrong, ("name", "arr"), "Which customers have ARR?") is False
    # order counts only when the question asks for one
    flipped = rows(["c", "t"], ["Bolt", 20], ["Acme", 10])
    assert required_rows(gold, flipped, ("name", "arr"), "List customers by ARR")
    assert not required_rows(gold, flipped, ("name", "arr"), "Rank customers by ARR")
    # entity-only answers collapse duplicates (one row per ticket still names the customers)
    dup = rows(["c", "ticket"], ["Acme", "T1"], ["Acme", "T2"], ["Bolt", "T3"])
    assert required_rows(gold, dup, ("name",), "Which customers wrote in?")
    # a superlative without a count passes with the gold top row
    top = rows(["c", "t"], ["Bolt", 20])
    ranked = rows(["name", "arr"], ["Bolt", 20.0], ["Acme", 10.0])
    assert required_rows(ranked, top, ("name", "arr"), "Who has the most ARR?")
    assert not required_rows(ranked, top, ("name", "arr"), "Show the top 2 by ARR")
    # unknown required column: the caller falls back to exact
    assert required_rows(gold, got, ("nope",), "q") is None
    assert cell_equal("2025-06-01T10:00:00", "2025-06-01") and cell_equal(" acme ", "Acme")
    assert cell_equal(3.1416, 3.14, 2) and not cell_equal(3.1416, 3.14)
    assert not cell_equal(True, 1) and cell_equal(1, 1.0)


def test_ambiguous_outcomes_are_counted_resolved_unresolved_and_by_oracle():
    item = Item("a", "q", "MATCH (n) RETURN n", {}, True, "s")
    ambiguous = Result(
        item, "ambiguous", "", False, False, "", 0.0, 0.0, False,
        candidates_exact=(False, True), resolved_exact=False, resolved_lenient=False,
        candidates_required=(False, True), resolved_required=False,
    )  # fmt: skip
    refused = Result(Item("u", "u", "", {}, False, "u"), "refused", "", False, False, "x", 0, 0,
                     False)  # fmt: skip
    summary = summarise([ambiguous, refused])
    assert summary["headline"] == {"scorer": "required", "resolved": 0.5, "unresolved": 0.5,
                                   "oracle": 1.0}  # fmt: skip
    assert summary["scores"]["exact"]["oracle"] == 1.0 and refused.correct


def test_required_columns_come_from_the_record_or_a_sidecar(tmp_path):
    path = tmp_path / "q.jsonl"
    lines = [
        {"id": "A", "shape_id": "s1", "question": "a", "cypher": "X", "required": ["x"]},
        {"id": "B", "shape_id": "s1", "question": "b", "cypher": "X"},
        {"id": "C", "shape_id": "s2", "question": "c", "cypher": "X"},
        {"id": "D", "shape_id": "s3", "question": "d", "cypher": "X"},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines))
    (tmp_path / "q.required.json").write_text(
        json.dumps({"shapes": {"s1": ["s"], "s2": ["t"]}, "questions": {"C": ["c"]}})
    )
    got = {i.id: i.required for i in load_items(path)}
    assert got == {"A": ("x",), "B": ("s",), "C": ("c",), "D": ()}
