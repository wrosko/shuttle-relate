"""Batches on the page: "Run the rest" of the tour and "Run all" of More to try (web.WebSession)."""

from __future__ import annotations

import threading
import time

from shuttle.session.model import Tour, TourStep, Try
from tests.test_session import FILES, Agent, data_sets, say, settle, teach_files, wait, web_session

Q = ("How many commits?", "Who committed most?", "Which file changed most?")


def tour_of(steps=(), tries=None):
    tries = (
        tries
        if tries is not None
        else tuple(
            Try("New", q, who) for q, who in zip(Q, ("agent-a", "agent-b", "agent-c"), strict=True)
        )
    )
    return Tour("commits", "a test", tuple(steps), tries=tries)


def asked(session):
    return [e["text"] for e in session.state()["events"] if e["t"] == "question"]


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("never happened")


def test_run_all_asks_every_item_in_order_and_marks_each(commits_path, tmp_path):
    session = web_session(
        commits_path, tmp_path, Agent([say("1")], [say("2")], [say("3")]), tour_of()
    )
    session.pause = 0
    try:
        offer = session.state()["offers"]["more"]
        assert (offer["count"], offer["fits"]) == (3, 3) and offer["usd"] > 0
        assert session.do("batch", "", "more") == ""
        done = wait(session)
        assert asked(session) == list(Q)
        assert all(t["result"] is not None for t in done["tries"]["items"])
        assert done["tries"]["ran"] == 3
        kept = {k: done["batch"][k] for k in ("kind", "total", "done", "running")}
        assert kept == {"kind": "more", "total": 3, "done": 3, "running": False}
        assert done["batch"]["ended"] == "done"
        assert done["offers"]["more"]["count"] == 0
        assert session.do("batch", "", "more") == "nothing left to run"
        assert session.do("batch", "", "nope").startswith("there is no batch")
    finally:
        session.close()


def test_stop_ends_the_batch_after_the_question_under_way(commits_path, tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow(messages):
        started.set()
        release.wait(5)
        return [say("1")]

    session = web_session(commits_path, tmp_path, Agent(slow, [say("2")], [say("3")]), tour_of())
    session.pause = 0
    try:
        assert session.do("stop") == "no batch is running"
        assert session.do("batch", "", "more") == ""
        assert started.wait(5)
        state = session.state()
        assert state["batch"]["running"] and state["batch"]["now"] == {
            "text": Q[0],
            "who": "agent-a",
        }
        assert session.do("stop") == ""
        assert session.state()["batch"]["stopping"]
        release.set()  # the question under way finishes; nothing after it starts
        done = wait(session)
        assert asked(session) == [Q[0]]
        assert done["tries"]["items"][0]["result"] is not None
        assert done["batch"]["done"] == 1 and done["batch"]["ended"] == "stopped"
    finally:
        release.set()
        session.close()


def test_stop_during_the_pause_between_items(commits_path, tmp_path):
    session = web_session(
        commits_path, tmp_path, Agent([say("1")], [say("2")], [say("3")]), tour_of()
    )
    session.pause = 30
    try:
        session.do("batch", "", "more")
        until(lambda: session.state()["batch"]["done"] == 1)
        assert session.do("stop") == ""
        done = wait(session)
        assert asked(session) == [Q[0]] and done["batch"]["ended"] == "stopped"
    finally:
        session.close()


def test_the_budget_limits_and_stops_a_batch(commits_path, tmp_path):
    # the estimate decides how many are offered; what was spent stops the batch
    session = web_session(
        commits_path, tmp_path, Agent([say("1")], [say("2")], [say("3")], cost=0.01), tour_of()
    )
    session.pause = 0
    try:
        session.shell.budget_usd = 0.004
        offer = session.state()["offers"]["more"]
        assert (offer["count"], offer["fits"]) == (3, 2)
        session.shell.budget_usd = 0.015
        assert session.state()["offers"]["more"]["fits"] == 3
        session.do("batch", "", "more")
        done = wait(session)
        assert asked(session) == list(Q[:2])
        assert done["batch"]["ended"] == "budget" and done["batch"]["done"] == 2
        assert session.do("batch", "", "more") == "the budget is spent"
    finally:
        session.close()


def test_a_second_request_mid_batch_is_refused_so_a_reload_never_runs_twice(commits_path, tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow(messages):
        started.set()
        release.wait(5)
        return [say("1")]

    session = web_session(commits_path, tmp_path, Agent(slow, [say("2")], [say("3")]), tour_of())
    session.pause = 0
    try:
        session.do("batch", "", "more")
        assert started.wait(5)
        # a reloaded page reads the batch from the start of the log and sends nothing
        fresh = session.state(after=0)
        assert fresh["busy"] and fresh["batch"]["running"] and fresh["batch"]["total"] == 3
        refused = "the agent is still working on the last request"
        assert session.do("batch", "", "more") == refused
        assert session.do("ask", "agent-b", Q[1]) == refused
        release.set()
        wait(session)
        assert asked(session) == list(Q)
    finally:
        release.set()
        session.close()


def test_run_the_rest_runs_tour_steps_as_single_clicks_do(commits_path, tmp_path):
    steps = (
        TourStep("ask", FILES, "agent-a", "worked out", shows="First"),
        TourStep("why", look_for="the path", shows="First"),
    )
    session = web_session(commits_path, tmp_path, Agent(*teach_files()), tour_of(steps, ()))
    session.pause = 0
    try:
        assert session.state()["offers"]["tour"]["count"] == 2
        session.do("batch", "", "tour")
        done = wait(session)
        assert done["done"] == [0, 1] and done["next_step"] == 2
        kinds = [e["kind"] for e in done["events"] if e["t"] == "intro"]
        assert kinds == ["ask", "why"] and any(e["t"] == "why" for e in done["events"])
        assert done["batch"]["ended"] == "done" and done["offers"]["tour"]["count"] == 0
    finally:
        session.close()


def test_a_tour_step_that_cannot_run_stops_the_batch(commits_path, tmp_path):
    steps = (TourStep("why", look_for="the path", shows="First"),)  # nothing answered yet
    session = web_session(commits_path, tmp_path, Agent(), tour_of(steps, ()))
    session.pause = 0
    try:
        session.do("batch", "", "tour")
        done = wait(session)
        assert done["done"] == [] and done["batch"]["ended"] == "blocked"
        assert any(e["t"] == "error" for e in done["events"])
    finally:
        session.close()


def test_an_error_stops_the_batch(commits_path, tmp_path):
    def broken(messages):
        raise RuntimeError("boom")

    session = web_session(commits_path, tmp_path, Agent(broken, [say("2")]), tour_of())
    session.pause = 0
    try:
        session.do("batch", "", "more")
        done = wait(session)
        assert done["batch"]["ended"] == "error" and asked(session) == [Q[0]]
    finally:
        session.close()


def test_the_data_set_switch_is_refused_mid_batch(commits_path, support_path, tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow(messages):
        started.set()
        release.wait(5)
        return [say("1")]

    sets, _ = data_sets(commits_path, support_path, tmp_path, Agent(slow, [say("2")], [say("3")]))
    session = sets.current
    session.shell.tour = tour_of(session.shell.tour.steps)
    session.pause = 0
    try:
        assert sets.do("batch", "", "more") == ""
        assert started.wait(5)
        assert sets.do("switch", "", "support") == "the agent is still working on the last request"
        assert sets.do("stop") == ""
        release.set()
        state = settle(sets)
        assert state["data"] == "commits" and state["batch"]["ended"] == "stopped"
    finally:
        release.set()
        sets.close()


def test_run_all_asks_an_example_question_a_row_depends_on_first(commits_path, tmp_path):
    chip = "Which files are there?"
    tries = (
        Try("New", Q[0], "agent-a"),
        Try("Other words", Q[1], "agent-b", after=chip, short="files"),
        Try("Other value", Q[2], "agent-c", after=chip, short="files"),
    )
    tour = Tour("commits", "a test", (), more=(chip,), tries=tries)
    turns = [[say(str(i))] for i in range(4)]
    session = web_session(commits_path, tmp_path, Agent(*turns), tour)
    session.pause = 0
    try:
        offer = session.state()["offers"]["more"]
        assert (offer["count"], offer["fits"]) == (3, 3)  # the rows; the example adds cost only
        session.do("batch", "", "more")
        done = wait(session)
        assert asked(session) == [Q[0], chip, Q[1], Q[2]]  # asked once, before the first row
        whos = [e["who"] for e in done["events"] if e["t"] == "question"]
        assert all(a != b for a, b in zip(whos, whos[1:], strict=False))  # never a follow-up
        assert done["batch"]["done"] == 3 and done["batch"]["ended"] == "done"
    finally:
        session.close()


def test_each_row_lists_the_asker_it_runs_as(commits_path, tmp_path):
    # two rows by one asker: the second would be a follow-up, so it lists, and runs as, another
    tries = (Try("New", Q[0], "agent-a"), Try("New", Q[1], "agent-a"), Try("New", Q[2], "agent-b"))
    session = web_session(
        commits_path, tmp_path, Agent([say("1")], [say("2")], [say("3")]), tour_of((), tries)
    )
    session.pause = 0
    try:
        listed = [t["who"] for t in session.state()["tries"]["items"]]
        session.do("batch", "", "more")
        done = wait(session)
        whos = [e["who"] for e in done["events"] if e["t"] == "question"]
        assert whos == listed and listed[0] != listed[1]
        assert [t["result"]["who"] for t in done["tries"]["items"]] == listed
    finally:
        session.close()


def test_a_row_whose_rows_changed_reads_changed_and_counts_as_from_memory():
    from types import SimpleNamespace

    from shuttle.session.model import FROM_MEMORY, WORKED_OUT
    from shuttle.session.web import tries

    tour = tour_of()
    ask = lambda q, who, source: SimpleNamespace(  # noqa: E731
        question=q, who=who, answer="ok", failure="", source=source, seconds=1.0
    )
    a, b = ask(Q[0], "agent-a", FROM_MEMORY), ask(Q[1], "agent-b", FROM_MEMORY)
    c = ask(Q[2], "agent-c", WORKED_OUT)
    got = tries(tour, [a, b, c], [], frozenset({id(b)}))
    assert [t["result"]["verdict"] for t in got["items"]] == [
        "From memory",
        "Changed",
        "Worked out now",
    ]
    assert (got["ran"], got["from_memory"]) == (3, 2)
