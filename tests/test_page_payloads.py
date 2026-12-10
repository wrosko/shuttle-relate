"""What the page is sent for nested answer rows, for a correction, and for the shelf's pairs."""

from __future__ import annotations

from shuttle.session import graphview, web
from shuttle.session.model import Step

NESTED_ROW = [
    14096,
    ["United Kingdom"],
    [
        {"product": "CRUK Commission", "invoices": 14, "qty": -14},
        {"product": "PHOTO FRAME", "invoices": 4, "tags": ["a", "b"]},
    ],
    {"share": 0.5},
]


def test_a_cell_holding_a_list_or_a_map_is_never_sent_as_json():
    number, plain, table, one = (web.cell(v) for v in NESTED_ROW)
    assert number == "14096" and plain == "United Kingdom"
    assert table == {
        "columns": ["product", "invoices", "qty", "tags"],
        "rows": [["CRUK Commission", "14", "-14", ""], ["PHOTO FRAME", "4", "", "a, b"]],
        "count": 2,
    }
    assert one == {"columns": ["share"], "rows": [["0.50"]], "count": 1}
    assert web.cell([1, 2.5, "x"]) == "1, 2.50, x" and web.cell([]) == ""
    long = web.cell([{"n": i} for i in range(web.NESTED_SHOWN + 3)])
    assert long["count"] == web.NESTED_SHOWN + 3 and len(long["rows"]) == web.NESTED_SHOWN


def test_a_step_with_nested_rows_reaches_the_page_as_tables():
    data = {"columns": ["customer", "country", "top_cancelled", "rate"], "rows": [NESTED_ROW]}
    step = Step(
        "run", {"query": "MATCH (c:Customer) RETURN c", "params": {}}, data | {"row_count": 1}
    )
    event = web.step_event(1, step)
    assert event["columns"] == data["columns"] and event["row_count"] == 1
    cells = event["rows"][0]
    assert cells[0] == "14096" and cells[1] == "United Kingdom"
    assert cells[2]["count"] == 2 and cells[2]["columns"][0] == "product"
    assert not any(isinstance(c, str) and c.lstrip().startswith(("[", "{")) for c in cells)


RECALL = {
    "id": "old",
    "question": "What is the overdue balance of the enterprise accounts?",
    "query": "MATCH (c:Customer {segment: $seg})-[:HAS_INVOICE]->(i:Invoice {status: $status}) "
    "RETURN sum(i.amount) AS overdue_balance",
    "served": [{"answer": "a1", "params": {"seg": "Enterprise", "status": "overdue"}}],
    "corrected_by": [{"by": "you", "note": "plan tier was meant", "written_for": []}],
    "opinions": [
        {"reads": '"enterprise"', "field": "Customer.segment", "other_field": "Customer.plan_tier"}
    ],
    "corrected": {"by": "you", "served": True, "answers": 2},
    "recompute": {
        "recomputed": [
            {
                "answer": "a1",
                "question": "What is the overdue balance of the enterprise accounts?",
                "agents": ["finance-agent"],
                "params": {"tier": "enterprise", "status": "overdue"},
                "filled": [
                    {"field": "Customer.plan_tier", "value": "enterprise"},
                    {"field": "Invoice.status", "value": "overdue"},
                ],
                "old_rows": 1,
                "new_rows": 1,
            },
            {
                "answer": "gone",
                "question": "How much do enterprise accounts owe?",
                "agents": ["ops-agent"],
                "params": {"tier": "enterprise", "status": "overdue"},
                "filled": [],
                "old_rows": 1,
                "new_rows": 1,
            },
        ],
        "skipped": [{"question": "q", "why": "w"}],
    },
}
ANSWERS = {
    "a1": {"rows": [[2, 8624.0]], "params": {"seg": "Enterprise", "status": "overdue"}},
    "new": {"rows": [[4, 11950.4]], "params": {"tier": "enterprise", "status": "overdue"}},
}


def test_a_correction_says_the_two_readings_and_what_was_run_again():
    step = Step("recall", {"template_id": "old", "correct_with": "new", "note": "typed"}, RECALL)
    said = web.correction(step, ANSWERS)
    assert said["phrase"] == "enterprise"
    assert said["was"] == "segment = Enterprise" and said["now"] == "plan tier = enterprise"
    assert said["by"] == "you" and said["served"] is True and said["skipped"] == 1
    first, second = said["rerun"]
    assert first["who"] == "finance-agent" and first["was"] == "8,624.00"
    assert first["now"] == "11,950.40"  # the correcting query's run with the same parameters
    assert second["who"] == "ops-agent" and second["was"] == ""  # rows not held: no figure
    assert second["now"] == "11,950.40" and second["new_rows"] == 1


def test_a_correction_without_differing_filters_falls_back_and_never_invents():
    same = {
        **RECALL,
        "query": "MATCH (p:Product) RETURN p.name, sum(p.qty)",
        "served": [],
        "recompute": {"recomputed": [], "skipped": []},
        "corrected": {"by": "you", "served": False},
    }
    said = web.correction(
        Step("recall", {"correct_with": "new", "note": "revenue was meant"}, same), {}
    )
    assert (said["was"], said["now"]) == (
        "Customer.segment",
        "Customer.plan_tier",
    )  # the memory's note
    bare = web.correction(
        Step(
            "recall", {"correct_with": "new", "note": "revenue was meant"}, same | {"opinions": []}
        ),
        {},
    )
    assert bare["was"] == "" and bare["now"] == "revenue was meant"  # the person's own words
    assert bare["served"] is False and bare["rerun"] == [] and bare["phrase"] == ""


def test_headline_is_one_figure_or_a_row_count():
    assert web.headline(None) == ""
    assert web.headline({"rows": [["Acme", 3, 12.5]]}) == "12.50"
    assert web.headline({"rows": [["Acme"]]}) == "Acme"
    assert web.headline({"rows": [[1], [2]]}) == "2 rows" and web.headline({"rows": []}) == "0 rows"


def test_the_shelf_says_which_item_each_one_replaced():
    graph = {
        "nodes": [
            {"label": "Template", "id": "t1", "question": "Q", "corrected": 1, "served": True,
             "written_by": "agent:a", "at": "1"},
            {"label": "Template", "id": "t2", "question": "Q", "corrected": 0, "served": True,
             "written_by": "agent:you", "at": "2"},
            {"label": "Finding", "id": "f1", "title": "F", "superseded": 1, "at": "3"},
            {"label": "Finding", "id": "f2", "title": "F (refreshed)", "superseded": 0, "at": "4"},
        ],
        "edges": [
            {"start": "t2", "type": "CORRECTS", "end": "t1"},
            {"start": "f2", "type": "SUPERSEDES", "end": "f1"},
        ],
    }  # fmt: skip
    by_id = {item["id"]: item for item in graphview.shelf(graph)}
    assert by_id["t2"]["replaces"] == "t1" and by_id["t1"]["replaces"] == ""
    assert by_id["f2"]["replaces"] == "f1" and by_id["f1"]["replaces"] == ""
    assert by_id["t1"]["state"] == "corrected" and by_id["f1"]["state"] == "replaced"
