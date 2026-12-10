"""What counts as a stored conclusion about the question, and what may be stored as one.

The pairs below are from an off-script QA run of `shuttle try` (NTSB, the company data, the
retail data): each question, and a stored conclusion `find` returned for it, labelled by hand as
about the question or not (by the Claude Code session that made this change, not by a person).
FakeProvider (hash embedder) only; tmp_path stores; no model call, except the opt-in live check
of the judge at the end (`SHUTTLE_LIVE=1`).
"""

import os
import re

import pytest
import relate

from shuttle import findings
from shuttle.errors import ShuttleError
from shuttle.findings.flow import on_question
from shuttle.findings.model import Finding, Support
from shuttle.pipeline import open_graph
from shuttle.providers import FakeProvider
from shuttle.providers.embedding import HashEmbedder
from shuttle.session import narrate
from shuttle.session.loop import run_exchange
from shuttle.session.model import FROM_FINDING, REFUSED
from shuttle.session.prompts import NOTE_REMINDER, REMINDER
from shuttle.session.toolbox import Toolbox
from tests.test_session import BILLING, OVERDUE, Agent, decide, result_of, say, use


def stored(title, question, *asked, text=""):
    """A finding as the QA memory held it: its title, its question, the questions of the
    answers it rests on and its text (which only the judge reads)."""
    rests = tuple(Support(f"a{n}", q) for n, q in enumerate(asked or (question,)))
    return Finding("f", "g", title, text, question=question, rests_on=rests)


HELI = stored(
    "Helicopter accidents count (HELI category, ACC events)",
    "How many accidents involved helicopters?",
    text="Helicopter accidents: 193. Aircraft with acft_category HELI were joined to events via "
    "EV_ID and counted where ev_type is ACC (distinct events). The category check showed 198 HELI "
    "aircraft in the aircraft table, out of 1,455 AIR and other categories.",
)
DAMAGE = stored(
    "Accidents with substantial damage",
    "how many acidents had substancial damage",
    text="1292 accidents (ev_type ACC) had substantial damage. Counted distinct events linked "
    "through aircraft EV_ID where aircraft.damage = 'SUBS'. The damage code SUBS is the largest "
    "group of aircraft damage values (1302 aircraft rows), and the query counts distinct events "
    "so accidents with several aircraft are counted once.",
)
STATES = stored(
    "Incidents per state: all tied at one",
    "Which five states had the most incidents?",
    "How many incidents per state, ranked?",
    "Which five states had the most incidents?",
    text="Read as ev_type INC (incidents, distinct from ACC accidents), events are linked to "
    "states via EV_STATE. Only 11 states have any INC event, and each has exactly one: AL, CA, "
    "FL, HI, IN, NV, NY, OH, OK, PA, TX. So there is no meaningful top five; any five-state LIMIT "
    "result is an arbitrary tie.",
)
CEO = stored(
    "Direct reports of the CEO",
    "Who reports directly to the CEO?",
    text='The CEO is Selmon Wintston (EMP-00002), the only employee whose role is "Chief '
    'Executive Officer". Four employees have a REPORTS_TO relationship to him: Jolin Neskwick '
    "(EMP-00006, VP Product), Kadric Verdham (EMP-00007, VP Customer Success), Orides Torven "
    "(EMP-00005, Chief Technology Officer) and Wilki Torvley (EMP-00008, VP Support). All four "
    "are active.",
)
GUESS = stored(
    "No escalated marker on tickets; urgent open ticket is the closest proxy",
    "how mny ticktes are escalted rn?",
    text="The Ticket data has no escalated status, and no tag, status or channel contains "
    "'escalat'. Ticket statuses are closed, resolved, pending and open. The closest proxy is "
    "priority 'urgent' on a ticket that is not closed: one ticket (pending, urgent). Reading "
    "taken: 'escalated' as urgent priority and still open. This is unconfirmed.",
)
CANCEL = stored(
    "Top 5 customers: cancellation share, country and top cancelled products",
    "Look at our top 5 customers by order value. For each, what share of what they ordered "
    "was later cancelled, which country are they in, and which products did they cancel most? "
    "Which of them is the biggest cancellation risk?",
    text="Cancellations are identified as invoices whose Invoice number starts with 'C'. Top 5 "
    "customers by non-cancelled order value: 14646 (268,478; 0.27% cancelled by value, "
    "Netherlands); 18102 (248,171.76; 1.30%, United Kingdom); 17450 (192,988.39; 3.66%, United "
    "Kingdom); 14911 (136,846.14; 8.22%, EIRE); 12415 (124,914.53; 0.95%, Australia). Highest "
    "cancellation risk by value share: 14911.",
)
# the company tour's step 7 conclusion (as a live run wrote it) and two of the shipped demo
# memory's: rewordings that share one or two words with them
OVERDUE_SPLIT = stored(
    "Overdue invoices: concentration by segment and billing cycle; top customer",
    "What do the overdue invoices have in common? Split the overdue amount by customer segment "
    "and by billing cycle, and name the customer with the largest overdue balance.",
    text="Overdue invoices are mostly on monthly-billed subscriptions, mostly SMB. Split by "
    "segment and billing cycle: SMB monthly 19 invoices 30638.96; SMB annual 1 invoice 10054.8; "
    "Enterprise monthly 1 invoice 8624.0. Largest overdue balance: Lantern Freight Ridge.",
)
SPIKE = stored(
    "October 2026 ticket spike: INC-0054 / DEP-000826 and product breakdown",
    "How many tickets were opened in October 2026 compared with September 2026?",
    text="October 2026 had 41 tickets opened vs 20 in September 2026 (about double). Of the "
    "October tickets, 10 were linked to incidents; INC-0054 (SEV1) drove 9 of them. INC-0054 was "
    "caused by deployment DEP-000826 (rolled back).",
)
REWORDED = [
    ("Where is the overdue money concentrated?", OVERDUE_SPLIT),
    ("why did support tickets jump in October", SPIKE),
]
BOARD = (
    "I am preparing a board deck and my manager, who is very particular about numbers, asked me "
    "to double-check something that came up in yesterday's meeting. "
    * 6
    + "So, after all that: how many customers do we have in each region?"
)
ABOUT = [
    ("How many accidents involved helicopters?", HELI),
    ("Number of helicopter accidents?", HELI),
    ("How many helicopter accidents were there?", HELI),
    ("how many acidents had substancial damage", DAMAGE),
    ("What share of accidents had substantial damage?", DAMAGE),
    ("Which five states had the most incidents?", STATES),
    ("Who reports directly to the CEO?", CEO),
    ("Who are the CEO's direct reports?", CEO),
    ("Which of our biggest customers cancel the most?", CANCEL),
]
NOT_ABOUT = [
    ("How many fatal accidents were there?", HELI),
    ("How many accidents happened in Texas?", HELI),
    ("How many fatal accidents happened in visual meteorological conditions?", HELI),
    ("Which three states had the most accidents?", HELI),
    ("Which month had the fewest accidents?", HELI),
    ("How many accidents happened in California in July?", HELI),
    ("How many fatal accidents happened in VMC?", HELI),
    ("How many accidents occurred in the state of Washington?", HELI),
    ("Which engine manufacturer appears most often in accidents?", HELI),
    ("How many accidents happened at night?", HELI),
    ("Which month had the most accidents?", HELI),
    ("How many accidents involved amateur-built aircraft?", HELI),
    ("How many accidents were Part 135 operations?", HELI),
    ("How many accidents happened outside the United States?", HELI),
    ("Which pilots had the most accidents?", HELI),
    ("How many fatal accidents were there?", DAMAGE),
    ("Which three states had the most accidents?", DAMAGE),
    ("Which month had the fewest accidents?", DAMAGE),
    ("Which five states had the most fatal accidents?", STATES),
    ("How many accidents occurred in the state of Washington?", STATES),
    ("Give me the number of customers per region", CEO),
    ("How many trial customers are there in each region?", CEO),
    ("Which employees are on call for tier 3 services?", CEO),
    ("Who are our largest customers?", CEO),
    ("Customer count by region, please", CEO),
    ("How many customers are in North America?", CEO),
    ("Which services did deployments by Velvea Wintston cause incidents in?", CEO),
    (BOARD, CEO),
    ("How many tickets did EMEA customers open?", GUESS),
    ("What is the average resolution time for urgent tickets opened in 2025?", GUESS),
    ("Which product has the most tickets?", GUESS),
    ("Which products are most often bought together with the REGENCY CAKESTAND 3 TIER?", CANCEL),
    ("Who are our top 10 customers by revenue?", CANCEL),
    # the two the floor lets through, as measured: words alone cannot tell gliders from
    # helicopters, and the guess (which `note` now refuses) is about open tickets
    ("How many accidents involved gliders?", HELI),
    ("How many open tickets are there?", GUESS),
]
LET_THROUGH = NOT_ABOUT[-2:]


def test_the_floor_on_the_measured_pairs():
    assert [q for q, f in ABOUT if not on_question(q, f)] == []
    assert [q for q, f in NOT_ABOUT if on_question(q, f)] == [q for q, _ in LET_THROUGH]


def test_the_hash_embedders_cosine_does_not_separate_the_pairs():
    """Why the floor is on words and not on the hashed vector: on the pairs above the hashed
    cosine of an unrelated question can be higher than that of a rewording (a question shares
    "how many accidents" with every other one)."""
    emb = HashEmbedder()

    def cos(question, finding):
        a, b = emb.embed([question, f"{finding.title} {finding.question}"])
        return sum(x * y for x, y in zip(a, b, strict=True))

    related = min(cos(q, f) for q, f in ABOUT)
    unrelated = max(cos(q, f) for q, f in NOT_ABOUT)
    assert unrelated > related + 0.1


def test_words_alone_miss_a_rewording_that_shares_one_word():
    """Why `find` asks a judge: the tour's own rewording shares one word with its conclusion,
    as "How many accidents happened in Texas?" does with the helicopter count."""
    assert [on_question(q, f) for q, f in REWORDED] == [False, False]


@pytest.mark.skipif(os.environ.get("SHUTTLE_LIVE") != "1", reason="set SHUTTLE_LIVE=1")
def test_live_the_judge_separates_the_measured_pairs():
    """`SHUTTLE_LIVE=1 uv run pytest tests/test_findings_floor.py -k live -s`: one decide call
    per pair on the configured decision model (google/gemini-decision-1: about $0.002)."""
    from shuttle.config import load_settings
    from shuttle.contracts import DecisionQuestion, DecisionType
    from shuttle.findings.flow import FITS, fits_state
    from shuttle.providers import build_provider

    provider = build_provider(load_settings(), lazy_generate=True)
    fits = DecisionQuestion("finding_fits", DecisionType.NOUL, FITS)
    cost, seen = 0.0, {}
    for about, pairs in ((True, ABOUT + REWORDED), (False, NOT_ABOUT)):
        for question, finding in pairs:
            result = provider.decide(fits_state(question, finding), (fits,))
            cost += result.cost_usd
            p = result.answer("finding_fits").p_true
            seen[(question, finding.title)] = p
            print(f"{'about' if about else 'not':5} p={p:.3f} {question[:60]} -> {finding.title}")
    print(f"{len(seen)} calls, ${cost:.4f}")
    wrong = [k for (q, f) in ABOUT + REWORDED if seen[(k := (q, f.title))] < 0.5]
    wrong += [k for (q, f) in NOT_ABOUT if seen[(k := (q, f.title))] >= 0.5]
    # measured once: the one miss is a share asked of a conclusion that states a count
    assert wrong in ([], [("What share of accidents had substantial damage?", DAMAGE.title)])


def test_one_word_and_long_questions():
    assert on_question("helicopters", HELI) and not on_question("gliders", HELI)
    assert not on_question("", HELI)
    # six of the long question's words are in its own wording: enough
    asked = "which countries are our top customers in, and what share of their orders cancel?"
    assert on_question(asked, CANCEL)


# --------------------------------------------------------------------------- find, end to end


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    if not graph.conn.closed:
        graph.conn.close()


TOUCHED = (
    "MATCH (a:Author {handle: $who})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
NOTHING = "MATCH (f:File {extension: 'rs'}) RETURN f.path AS path"
QUESTION = "Which files does ada keep changing?"


def ran(commits, ledger, query, params=None, question=QUESTION):
    from shuttle import teach

    return teach.run(query, params or {}, question, commits, ledger, caller="ada-agent").answer_id


def test_find_puts_a_finding_that_only_shares_a_word_under_nearby(commits, ledger):
    provider = FakeProvider(default_first=True)
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    findings.note("ada touched src/app.py and src/db.py.", "The files ada changes", commits,
                  ledger, provider, answer_ids=[answer], caller="ada-agent")  # fmt: skip
    near = findings.found_dict(findings.find("Which files are the largest?", commits, ledger,
                                             provider, check=False))  # fmt: skip
    assert near["status"] == "none" and near["findings"] == []
    assert [f["title"] for f in near["nearby"]] == ["The files ada changes"]
    assert set(near["nearby"][0]) == {"finding_id", "title", "kind", "by", "matched",
                                      "word_overlap", "on_question"}  # fmt: skip
    assert "text" not in near["nearby"][0] and "Do not answer from them" in near["nearby_note"]
    about = findings.found_dict(findings.find("Which files does ada change?", commits, ledger,
                                              provider))  # fmt: skip
    assert about["status"] == "found" and about["findings"][0]["on_question"] is True
    assert about["findings"][0]["freshness"]["status"] == "supported" and "nearby" not in about
    # filters select on their own: the question only ranks
    filtered = findings.find("Which files are the largest?", commits, ledger, provider,
                             check=False, filters=findings.Filters(agent="ada-agent"))  # fmt: skip
    assert [h.on_question for h in filtered] == [True]


def test_the_judge_decides_what_words_cannot(commits, ledger):
    """Structure proposes, a judge confirms: with `judge`, the decision model's verdict on the
    first hits replaces the one by words, and is recorded as a decision."""
    verdicts = {"Where does ada spend her time?": 0.9, "What does ada keep editing?": 0.1}

    def judge(state, question):
        if question.id != "finding_fits":
            return None
        return verdicts.get(state.splitlines()[0].removeprefix("User question: "))

    provider = FakeProvider(judge)
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    findings.note("ada touched src/app.py and src/db.py.", "The files ada changes", commits,
                  ledger, provider, answer_ids=[answer], caller="ada-agent")  # fmt: skip

    def found(question, judged=True):
        hits = findings.find(question, commits, ledger, provider, check=False, judge=judged)
        return [(h.on_question, h.judged) for h in hits]

    # a rewording that shares one word: near by words, about the question by the judge
    assert found("Where does ada spend her time?", judged=False) == [(False, None)]
    assert found("Where does ada spend her time?") == [(True, 0.9)]
    # shares two of three words, but the judge says it is another question
    assert found("What does ada keep editing?", judged=False) == [(True, None)]
    assert found("What does ada keep editing?") == [(False, 0.1)]
    # the model declines: the verdict by words stands
    assert found("Which files does ada change?") == [(True, None)]
    calls = len(provider.decide_calls)
    # the question the finding was written for: no call
    assert found(QUESTION) == [(True, None)] and len(provider.decide_calls) == calls
    slots = ledger.conn.execute(
        "MATCH (d:Decision {slot: 'finding_fits'}) RETURN count(d) AS n"
    ).data()[0]["n"]
    assert slots == 3  # every call is a decision on record, the declined one too


def test_a_judged_conclusion_records_each_stage_and_the_page_shows_them(commits, ledger):
    """With a recording open, `find` keeps the conclusion search, the judgment and the
    freshness check as they happened, and the session's stages are built from those alone."""
    from shuttle import matchlog
    from shuttle.session import matchview
    from shuttle.session.model import Step

    def judge(state, question):
        return 0.9 if question.id == "finding_fits" else None

    provider = FakeProvider(judge)
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    findings.note("ada touched src/app.py and src/db.py.", "The files ada changes", commits,
                  ledger, provider, answer_ids=[answer], caller="ada-agent")  # fmt: skip
    with matchlog.recording() as log:
        hits = findings.find("Where does ada spend her time?", commits, ledger, provider,
                             judge=True)  # fmt: skip
    runs = [r for r in log if isinstance(r, matchlog.SearchRun)]
    assert [r.purpose for r in runs] == [matchlog.CONCLUSION_SEARCH]
    assert runs[0].hits[0].id == hits[0].finding.id and "text" in runs[0].arms
    kinds = [r.kind for r in log if isinstance(r, matchlog.Event)]
    assert kinds == [matchlog.DECISION, matchlog.FINDING_FIT, matchlog.FRESHNESS]
    data = findings.found_dict(hits)
    decided = next(r for r in log if isinstance(r, matchlog.Event) and r.kind == "decision")
    decisions = {decided.get("decision_id"): {"model": "judge-1", "method": "model"}}
    step = Step("find", {}, data, observed=tuple(log))
    got = matchview.conclusion_stages(step, decisions, {hits[0].finding.id: "The files"})
    assert [s["key"] for s in got] == ["search", "judge", "fresh", "serve"]
    assert all(s["target"] == "conclusions" for s in got)
    assert got[0]["statement"] == runs[0].statement.strip()
    assert got[0]["candidates"][0]["question"] == "The files"
    assert got[1]["p"] == 0.9 and got[1]["accepted"] and got[1]["model"] == "judge-1"
    assert ["model", "judge-1"] in got[1]["recorded"]
    assert got[2]["status"] == "supported" and got[2]["changed"] == 0
    # judged not to fit: search and judge only, nothing served
    with matchlog.recording() as log:
        findings.find("Where does ada spend her time?", commits, ledger,
                      FakeProvider(lambda state, q: 0.1), judge=True)  # fmt: skip
    got = matchview.conclusion_stages(Step("find", {}, {}, observed=tuple(log)), {}, {})
    assert [s["key"] for s in got] == ["search", "judge"] and not got[1]["accepted"]
    # the very words it was written for: no model call, said so
    with matchlog.recording() as log:
        findings.find(QUESTION, commits, ledger, provider, judge=True)
    got = matchview.conclusion_stages(Step("find", {}, {}, observed=tuple(log)), {}, {})
    assert got[1]["how"] == "same words" and "no model call" in got[1]["fact"]


def test_a_judge_that_fails_leaves_the_verdict_by_words(commits, ledger):
    from shuttle.errors import ProviderError

    def broken(state, question):
        raise ProviderError("OpenRouter rejected the key")

    provider = FakeProvider(broken)
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    findings.note("ada touched src/app.py and src/db.py.", "The files ada changes", commits,
                  ledger, FakeProvider(), answer_ids=[answer], caller="ada-agent")  # fmt: skip
    hits = findings.find("Where does ada spend her time?", commits, ledger, provider, judge=True)
    assert [(h.on_question, h.judged) for h in hits] == [(False, None)]


# --------------------------------------------------------------------------- note refuses


def test_note_refuses_a_guess_and_a_conclusion_on_empty_rows(commits, ledger):
    provider = FakeProvider(default_first=True)
    rows = ran(commits, ledger, TOUCHED, {"who": "ada"})
    empty = ran(commits, ledger, NOTHING)
    guess = ("There is no escalated marker; urgent open is the closest proxy. This is "
             "unconfirmed.")  # fmt: skip
    for text in (guess, "Taking churned as cancelled, which is a guess.",
                 "I could not confirm which field marks it."):  # fmt: skip
        with pytest.raises(ShuttleError, match="unconfirmed or a guess"):
            findings.note(text, "A reading", commits, ledger, provider, answer_ids=[rows])
    with pytest.raises(ShuttleError, match="every answer it cites returned no rows"):
        findings.note("No file has extension rs.", "No rust", commits, ledger, provider,
                      answer_ids=[empty])  # fmt: skip
    assert ledger.conn.execute("MATCH (f:Finding) RETURN count(f) AS n").data()[0]["n"] == 0
    # what was ruled out may still be kept, as a dead end
    kept = findings.note(guess, "No escalated marker", commits, ledger, provider,
                         kind="dead_end", answer_ids=[empty])  # fmt: skip
    assert kept.finding.kind == "dead_end"
    # a conclusion that rests on rows, and also cites an empty step, is kept
    assert findings.note("ada touched two files; none is rust.", "ada's files", commits, ledger,
                         provider, answer_ids=[rows, empty]).finding.id  # fmt: skip


def test_the_reminders_do_not_push_a_guess_into_the_memory():
    for reminder in (REMINDER, NOTE_REMINDER):
        assert "only what the rows establish" in reminder
        assert "if nothing established is left, store nothing" in reminder


# --------------------------------------------------------------------------- the session


def refusing(state, question):
    """The data cannot answer any question; a stored conclusion answers only questions about
    who owes money (as the decision model judged the measured pairs: p 0.80 to 0.99 for the
    rewordings, at most 0.18 for the questions on another subject)."""
    if question.id == "answerable":
        return 0.02
    if question.id == "finding_fits":
        asked = state.splitlines()[0]
        return 0.9 if "owe" in asked else 0.05
    return decide(state, question)


@pytest.fixture
def billing_path(tmp_path):
    path = tmp_path / "billing.rl"
    conn = relate.connect(database=str(path))
    for statement in BILLING:
        conn.execute(statement)
    conn.close()
    return path


def test_a_refusal_beside_an_unrelated_conclusion_is_not_answered_from_it(billing_path, tmp_path):
    memory = tmp_path / "memory.rl"
    box = Toolbox(billing_path, memory, lambda ledger: FakeProvider(decide))
    q = "Who owes the most?"
    try:
        first = run_exchange(Agent(
            [use("run", query=OVERDUE, question=q)],
            lambda m: [use("note", text="Acme owes the most: 500.", title="Largest overdue "
                           "balance", question=q, answer_ids=[result_of(m)["answer_id"]])],
            [say("Acme, 500.")],
        ), box, "agent-a", q)  # fmt: skip
        assert first.last("note")
    finally:
        box.close()
    box = Toolbox(billing_path, memory, lambda ledger: FakeProvider(refusing))
    unrelated = "Which salesperson closed the most deals?"
    try:
        second = run_exchange(Agent(
            [use("ask", question=unrelated), use("find", question=unrelated)],
            [say("The data has no salespeople or deals, so this cannot be answered.")],
        ), box, "agent-b", unrelated)  # fmt: skip
        again = run_exchange(Agent(
            [use("ask", question="Who owes the most money?"),
             use("find", question="Who owes the most money?")],
            [say("Acme owes the most, by the stored finding of agent-a.")],
        ), box, "agent-c", "Who owes the most money?")  # fmt: skip
    finally:
        box.close()
    ask, find = second.steps
    assert ask.status == "refused" and find.status == "none"
    assert [f["title"] for f in find.data["nearby"]] == ["Largest overdue balance"]
    did, outcome, detail = narrate.step_lines(find)
    assert outcome == "nothing on this question; 1 on a nearby subject"
    assert not any("Acme owes the most" in line for line in detail)
    assert second.source == REFUSED
    closing = narrate.closing(second)
    assert "answered from a stored conclusion" not in closing
    assert closing.startswith("not answered from the data")
    # a rewording of the stored question still gets the conclusion, in full
    assert again.source == FROM_FINDING
    assert narrate.step_lines(again.steps[1])[1] == "found 1"


def test_a_note_the_memory_refuses_is_said_without_internal_ids(billing_path, tmp_path):
    box = Toolbox(billing_path, tmp_path / "memory.rl", lambda ledger: FakeProvider(decide))
    q = "How many helicopters had accidents?"
    try:
        exchange = run_exchange(Agent(
            [use("ask", question=q)],
            lambda m: [use("note", text="Acme owes 500.", title="Owed", question=q,
                           answer_ids=[result_of(m)["answer_id"]])],
            [say("I could not work it out.")],
        ), box, "agent-a", q, remind=False)  # fmt: skip
    finally:
        box.close()
    ask, note = exchange.steps
    assert ask.status == "not_in_memory" and note.error
    # the agent is told what is wrong, with the answer it cited
    assert "is not the result of a query" in note.text
    assert ask.data["answer_id"][:8] in note.text
    did, outcome, detail = narrate.step_lines(note)
    shown = " ".join([did, outcome, *detail])
    assert (did, outcome) == ("tried to store its conclusion", "not kept")
    assert "Error" not in shown and "executing tool" not in shown
    assert not re.search(r"[0-9a-f]{8}", shown)
    assert "an answer you cited is not the result of a query" in shown
