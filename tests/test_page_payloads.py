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
    # several rows: the name of the top one (a description before a code)
    assert web.headline({"rows": [["85123A", "WHITE HANGING HEART", 9], ["22423", "X", 3]]}) == (
        "top: WHITE HANGING HEART · 9"
    )


def test_a_correction_of_what_rows_are_ranked_by_reads_as_the_two_rankings():
    ranked = {
        **RECALL,
        "query": "MATCH (p:Product) RETURN p.code AS code, sum(p.qty) AS UnitsSold "
        "ORDER BY UnitsSold DESC LIMIT $n",
        "opinions": [],
        "corrected_by": [
            {
                "by": "you",
                "written_for": [],
                "query": "MATCH (p:Product) RETURN p.code AS code, sum(p.qty * p.price) AS "
                "Revenue ORDER BY Revenue DESC LIMIT $n",
            }
        ],
        "recompute": {
            "recomputed": [
                {
                    "answer": "a1",
                    "question": "What sells best?",
                    "agents": ["merch-a"],
                    "params": {"n": 10, "prefix": "C"},
                    "filled": [],
                    "old_rows": 10,
                    "new_rows": 10,
                    "new_first": ["P2", "RABBIT NIGHT LIGHT", 47513.37],
                }
            ],
            "skipped": [],
        },
    }
    # the session's own run of the correcting query had other parameters: not used
    answers = {
        "a1": {"rows": [["P1", "POPCORN HOLDER", 900], ["P3", "X", 1]], "params": {"n": 10}},
        "run": {"rows": [["P9", "SOMETHING ELSE", 1.0]], "params": {"p1": 10}},
    }
    said = web.correction(Step("recall", {"correct_with": "new", "note": "n"}, ranked), answers)
    assert (said["was"], said["now"]) == ("ranked by units sold", "ranked by revenue")
    assert said["rerun"][0]["was"] == "top: POPCORN HOLDER · 900"
    assert said["rerun"][0]["now"] == "top: RABBIT NIGHT LIGHT · 47,513.37"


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


def test_the_shelf_counts_answers_a_correction_reran_and_names_a_reading_for_some_askers():
    graph = {
        "nodes": [
            {"label": "Template", "id": "t1", "question": "Q", "served": True, "at": "1"},
            {"label": "Template", "id": "t2", "question": "Q", "served": True, "at": "2"},
            {"label": "Query", "id": "q2"},
            {"label": "Answer", "id": "old", "path": "registry"},
            {"label": "Answer", "id": "new1"},
            {"label": "Answer", "id": "new2"},
        ],
        "edges": [
            {"start": "t2", "type": "ALTERNATIVE_TO", "end": "t1"},
            {"start": "q2", "type": "INSTANCE_OF", "end": "t2"},
            {"start": "new1", "type": "FROM_QUERY", "end": "q2"},
            {"start": "new1", "type": "RECOMPILED_FROM", "end": "old"},
            {"start": "new2", "type": "FROM_QUERY", "end": "q2"},
            {"start": "new2", "type": "RECOMPILED_FROM", "end": "old"},
        ],
    }  # fmt: skip
    by_id = {item["id"]: item for item in graphview.shelf(graph)}
    assert by_id["t2"]["reran"] == 2 and by_id["t2"]["reused"] == 0 and by_id["t1"]["reran"] == 0
    assert by_id["t2"]["alternative_to"] == "t1" and by_id["t1"]["alternative_to"] == ""


def test_a_reading_whose_top_row_is_unchanged_names_the_first_row_that_changed():
    was = [["APAC", 7], ["EMEA", 30], ["LATAM", 4]]
    now = [["APAC", 7], ["EMEA", 27], ["LATAM", 4]]
    assert web.headline({"rows": was}) == web.headline({"rows": now}) == "top: APAC · 7"
    assert web.changed_headlines(was, now, "top: APAC · 7") == ("EMEA · 30", "EMEA · 27")
    assert web.changed_headlines(was, was, "same") == ("same", "same")
    scoped = {
        "id": "old",
        "query": "MATCH (c:Customer) WHERE c.status = $s RETURN c.region AS region, count(c) AS n",
        "served": [{"answer": "a1", "params": {"s": "active"}}],
        "corrected_by": [
            {
                "by": "finance-agent",
                "query": "MATCH (c:Customer) WHERE c.status IS NULL OR c.status <> $p "
                "RETURN c.region AS region, count(c) AS n",
            }
        ],
        "opinions": [],
        "recompute": {
            "recomputed": [
                {
                    "answer": "a1",
                    "agents": ["finance-agent"],
                    "params": {"p": "churned"},
                    "new_rows": 3,
                    "new_first": now[0],
                    "new_head": now,
                }
            ]
        },
    }
    step = Step("recall", {"correct_with": "new", "note": "For finance-agent, active is x"}, scoped)
    said = web.correction(step, {"a1": {"rows": was, "params": {"s": "active"}}})
    assert (said["was"], said["now"]) == ("status = active", "status empty or status ≠ churned")
    assert (said["rerun"][0]["was"], said["rerun"][0]["now"]) == ("EMEA · 30", "EMEA · 27")
