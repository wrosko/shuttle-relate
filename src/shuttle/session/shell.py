"""The interactive session of `shuttle try`.

A line is a question for the current agent, a command (`/why`, `/relate`, `/memory`,
`/change`, `/correct`, `/as`, ...) or, when empty, the next suggested step. A line of only
spaces does nothing: running a step costs money and changes the agent, so it takes a plain
Enter. Every question is a new conversation with the model: what carries over is only what is
in the memory file. `Shell` does no terminal work itself; it prints through `out`, so tests
drive it directly.

The budget: a model turn or a tool call is started only while the session has spent less than
`budget_usd`. Spend passes the budget only by what the one call that crossed it cost: one turn
of the agent, or the memory's judgments inside one tool call.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from shuttle import readings
from shuttle.errors import ShuttleError
from shuttle.graph import live
from shuttle.graph import readings as held_readings
from shuttle.providers.agent import AgentClient
from shuttle.session import narrate, prompts
from shuttle.session.loop import run_exchange
from shuttle.session.model import FROM_FINDING, FROM_MEMORY, Exchange, Step, Tour, TourStep
from shuttle.session.prompts import CORRECTION, CORRECTION_SCOPED, EARLIER, SINCE
from shuttle.session.toolbox import Toolbox
from shuttle.session.tours import CHANGES

HELP = """Type a question, or press Enter on an empty line for the next suggested step.
  /as NAME[@TEAM] ask as another agent (a new conversation that shares only the memory)
  /why            the path from the last answer to the stored query, its checks and its fields
  /relate [N]     the Relate statements behind step N of the last answer (default: the richest)
  /memory         what the memory holds now
  /correct TEXT   say what is wrong with the stored query behind the last answer
  /correct --for me|team|everyone TEXT   whose reading changes (default: everyone)
  /change [CYPHER]  change the working copy of the data (no argument: the prepared change)
  /tour           the suggested steps        /cost   what this session has spent and its budget
  /mcp            how to use this same memory from Claude Code or another MCP client
  /quit"""

SPACES = "A line of only spaces does nothing. Enter on an empty line runs the next suggested step."
# A suggested step's text that says the memory is empty: true only on an empty memory.
EMPTY_CLAIM = re.compile(r"\bmemory is (?:still )?empty\b", re.I)
OVER_BUDGET = "Error: not run: the session's spending limit is reached"


def usd(amount: float) -> str:
    """Dollars with as many decimals as the amount needs (at least two, at most six): a budget
    of $0.004 is not shown as $0.00."""
    text = f"{amount:.6f}".rstrip("0")
    whole, _, cents = text.partition(".")
    return f"{whole}.{cents.ljust(2, '0')}"


class Shell:
    def __init__(
        self,
        toolbox: Toolbox,
        client: AgentClient,
        *,
        tour: Tour | None = None,
        out: Callable[[str], None] = print,
        budget_usd: float = 1.0,
        working_copy: bool = False,
        who: str = "agent-a",
        today: dt.date | None = None,
        team: str = "",
    ):
        self.toolbox, self.client, self.tour, self.out = toolbox, client, tour, out
        # the agent is told the date the session started (system clock), so "current" and
        # "this year" mean now
        self.today = today or dt.date.today()
        self.system = prompts.system(self.today)
        self.budget_usd = budget_usd
        self.working_copy = working_copy
        self.who = tour.steps[0].who if tour and tour.steps and tour.steps[0].who else who
        if team:
            self.join(self.who, team)
        self.exchanges: list[Exchange] = []
        self.corrections: set[int] = set()  # the exchanges that made a scoped correction
        self.spent_usd = 0.0
        self.next_step = 0
        self.steps: list[Step] = []  # of the last answer or command, for /relate
        self.worked_out: dict[str, float] = {}  # stored query id -> seconds it took to work out
        self._under_way: Exchange | None = None  # the exchange under way, for the budget
        self._cost_shown: tuple[int, float] | None = None  # (questions, spent) at the last /cost

    # ------------------------------------------------------------------ input

    def handle(self, line: str) -> bool:
        """Act on one line. False when the session should end."""
        if not line.strip():
            if line.strip("\r\n"):  # spaces or tabs, typed: not the Enter that runs a step
                self.out(SPACES)
                return True
            return self.advance()
        line = line.strip()
        if not line.startswith("/"):
            self.ask(self.who, line, follow_up=True)
            return True
        name, _, rest = line[1:].partition(" ")
        rest = rest.strip()
        if name in ("quit", "exit", "q"):
            return False
        command = getattr(self, f"do_{name}", None)
        if command is None:
            self.out(f"unknown command /{name}; /help lists them")
            return True
        try:
            command(rest)
        except ShuttleError as error:
            self.out(f"shuttle: {error}")
        return True

    def advance(self) -> bool:
        """Run the next suggested step; True while the session goes on."""
        steps = self.tour.steps if self.tour else ()
        if self.next_step >= len(steps):
            self.out("No suggested step left. Type a question of your own, or /quit.")
            return True
        step = steps[self.next_step]
        self.next_step += 1
        self.out("")
        for line in narrate.wrap(
            f"step {self.next_step} of {len(steps)}: {self.step_intro(step)}", narrate.WIDTH, "  "
        ):
            self.out(line)
        try:
            self.run_step(step)
        except ShuttleError as error:
            self.out(f"shuttle: {error}")
        return True

    def step_intro(self, step: TourStep) -> str:
        """What a suggested step shows. A step written for an empty memory says so; that is
        said only when the memory is in fact empty."""
        if not EMPTY_CLAIM.search(step.look_for):
            return step.look_for
        held = live.summary(self.toolbox.ledger.conn)
        queries, findings = len(held["queries"]), len(held["findings"])
        if not queries and not findings:
            return step.look_for
        return (
            "This step was written for an empty memory, but this one already holds "
            f"{narrate._count(queries, 'stored query', 'stored queries')} and "
            f"{narrate._count(findings, 'conclusion')}, so the answer may come from memory "
            "instead of being worked out."
        )

    def run_step(self, step: TourStep) -> None:
        if step.kind == "ask":
            self.who = step.who or self.who
            self.ask(self.who, step.text)
        elif step.kind == "correct":
            self.who = step.who if step.who and step.who != "you" else self.who
            self.do_correct(step.text, when=step.when)
        else:
            getattr(self, f"do_{step.kind}")(step.text)

    # ------------------------------------------------------------------ asking

    def ask(self, who: str, question: str, *, message: str = "", follow_up: bool = False) -> None:
        if self.spent_usd >= self.budget_usd:
            self.out(
                f"This session has spent ${self.spent_usd:.4f} of its ${usd(self.budget_usd)} "
                f"budget (--budget {usd(self.budget_usd)}). Start it again to go on."
            )
            return
        earlier = self.exchanges[-1] if self.exchanges else None
        if follow_up and not message and earlier and earlier.who == who and earlier.answer:
            changed = self.changes_since(earlier)
            since = SINCE.format(changes="; ".join(changed)) if changed else ""
            message = EARLIER.format(
                question=earlier.question, answer=earlier.answer, since=since, now=question
            )
        self.show_question(who, question)
        self.steps = []
        try:
            exchange = run_exchange(
                self.client,
                _Metered(self),
                who,
                question,
                message=message,
                on_event=self._show,
                budget_left=self._budget_left,
                system=self.system,
            )
        except ShuttleError:
            self.out("")
            raise
        finally:
            self._under_way = None
        self.exchanges.append(exchange)
        self.spent_usd += exchange.cost_usd
        taught = exchange.last("remember", "remembered")
        if taught and (taught.data or {}).get("template_id"):
            self.worked_out.setdefault(str(taught.data["template_id"]), exchange.seconds)
        before = None
        if exchange.source == FROM_MEMORY:
            before = self.worked_out.get(exchange.template_id)
        self.show_closing(exchange, before)

    def changes_since(self, exchange: Exchange) -> list[str]:
        """What a person changed in the data after this exchange closed (the page only)."""
        return []

    def _budget_left(self, exchange: Exchange) -> float:
        """Dollars left before the next model turn, given the exchange so far."""
        self._under_way = exchange
        return self.budget_usd - self.spent_usd - exchange.cost_usd

    def budget_reached(self) -> bool:
        """Whether the session has spent its budget, the question under way included."""
        under_way = self._under_way.cost_usd if self._under_way is not None else 0.0
        return self.spent_usd + under_way >= self.budget_usd

    # ------------------------------------------------------------------ showing
    # What a session prints. `shuttle try --web` overrides these to send the same things to a
    # page as data.

    def show_question(self, who: str, question: str) -> None:
        self.out("")
        self.out(f"[{who}] {question}")

    def show_closing(self, exchange: Exchange, before: float | None) -> None:
        if exchange.failure:
            self.out(f"         no answer: {exchange.failure}")
        loose = self.loose_finding(exchange)
        if loose:
            # shown in one line when it came back; the agent answered from it, so show it whole
            self.out("")
            self.out(f"{narrate.INDENT}the stored conclusion it answered from:")
            for line in narrate.finding_lines(loose):
                self.out(f"{narrate.INDENT}{line}")
        self.out("")
        self.out(f"   {narrate.closing(exchange, before)}")
        statements = [s for step in exchange.steps for s in step.statements]
        if statements:
            ms = sum(s.ms for s in statements)
            self.out(
                f"   the memory graph ran {len(statements)} Relate statements for this, "
                f"{ms:.0f} ms in all"
            )

    @staticmethod
    def loose_finding(exchange: Exchange) -> dict[str, Any] | None:
        """The stored conclusion an answer came from when `find` matched it only loosely."""
        found = exchange.last("find", "found")
        findings = (found.data or {}).get("findings") or [] if found else []
        if exchange.source != FROM_FINDING or any(map(narrate.close_finding, findings)):
            return None
        return findings[0] if findings else None

    def show_why(self, step: Step) -> None:
        self.out("")
        self.out("why this answer: a path in the memory graph (no model call)")
        for line in narrate.why_lines(step.data or {}):
            self.out(f"  {line}")
        for line in narrate.wrap(f"({narrate.relate_note(step.statements)}. /relate shows it.)"):
            self.out(f"  {line}")

    def _show(self, event: tuple[str, Any]) -> None:
        kind, payload = event
        if kind == "step":
            step: Step = payload
            self.steps.append(step)
            did, outcome, detail = narrate.step_lines(step)
            self.out(f"  [{len(self.steps)}] {step.at:5.1f}s  {did}: {outcome}")
            for line in detail:
                self.out(f"{narrate.INDENT}{line}" if line else "")
            if step.supplied.get("supersedes"):
                self.out(
                    f"{narrate.INDENT}(the session linked it to the conclusion flagged out of "
                    "date above: the agent did not say what it replaces)"
                )
            note = narrate.relate_note(step.statements)
            if note:
                for line in narrate.wrap(f"({note}. /relate {len(self.steps)} shows it.)"):
                    self.out(f"{narrate.INDENT}{line}")
        elif kind == "says":
            for line in narrate.wrap(f"agent: {payload}"):
                self.out(f"{narrate.INDENT}{line}")
        elif kind == "reminded":
            what = (
                "store its conclusion, not only the single queries"
                if payload == "note"
                else "teach the memory what it worked out"
            )
            self.out(f"{narrate.INDENT}(the session reminded the agent to {what})")
        elif kind == "answer":
            self.out("")
            self.out("       answer")
            for line in narrate.wrap(narrate.tidy(payload)):
                self.out(f"{narrate.INDENT}{line}")

    # ------------------------------------------------------------------ commands

    def do_help(self, _: str = "") -> None:
        self.out(HELP)

    def do_as(self, name: str) -> None:
        if not name:
            self.out(f"asking as {self.who}; /as NAME changes it")
            return
        who, _, team = name.split()[0].partition("@")
        self.who = who or self.who
        said = f"asking as {self.who}: a new conversation; it shares only the memory"
        if team:
            self.join(self.who, team)
            said += f" (and team {team}'s readings)"
        self.out(said)

    def join(self, who: str, team: str) -> None:
        """Record in the memory that an agent belongs to a team: the team's readings of a
        wording are then served to it after its own."""
        held_readings.join_team(self.toolbox.ledger.conn, who, team)

    def do_tour(self, _: str = "") -> None:
        steps = self.tour.steps if self.tour else ()
        if not steps:
            self.out("No suggested steps for this data. Type a question.")
            return
        for index, step in enumerate(steps, 1):
            mark = ">" if index == self.next_step + 1 else " "
            what = f"{step.who} asks: {step.text}" if step.kind == "ask" else f"/{step.kind}"
            for n, line in enumerate(narrate.wrap(f"{mark}{index:2}. {what}", 92)):
                self.out(line if n == 0 else f"     {line}")
        self.out("Enter runs the step marked >.")

    def do_cost(self, _: str = "") -> None:
        agent = sum(e.agent_usd for e in self.exchanges)
        judged = sum(e.judgment_usd for e in self.exchanges)
        n = len(self.exchanges)
        over = self.spent_usd - self.budget_usd
        limit = (
            f"the budget is ${usd(self.budget_usd)}, passed by ${over:.4f} by the call that "
            "was running when it was reached"
            if over > 0
            else f"the session stops at ${usd(self.budget_usd)}"
        )
        self.out(
            f"{n} question{'' if n == 1 else 's'}: ${self.spent_usd:.4f} "
            f"(agent ${agent:.4f} on {self.client.model}, memory judgments ${judged:.4f}); "
            f"{limit}"
        )
        self._cost_shown = (n, self.spent_usd)

    def final_cost(self) -> None:
        """The spend line at the end of a session, unless /cost just said the same."""
        if self._cost_shown != (len(self.exchanges), self.spent_usd):
            self.do_cost()

    def do_why(self, _: str = "") -> None:
        last = self._last_answered()
        if last is None:
            self.out("No answer yet to explain. Ask a question first.")
            return
        step = self.toolbox.call("why", {"answer_id": last.answer_id})
        self.steps = [step]
        if step.error or step.data is None:
            self.out(f"shuttle: {step.text}")
            return
        self.show_why(step)

    def do_relate(self, which: str = "") -> None:
        if not self.steps:
            self.out("Nothing yet. Ask a question, then /relate shows what the memory ran.")
            return
        if which:
            if not which.isdigit() or not 1 <= int(which) <= len(self.steps):
                self.out(f"/relate takes a step number from 1 to {len(self.steps)}")
                return
            index = int(which)
        else:  # the step whose statements use the most features
            scored = [
                (sum(len(s.features) for s in narrate.headline(step.statements)), -i)
                for i, step in enumerate(self.steps)
            ]
            index = -max(scored)[1] + 1
        step = self.steps[index - 1]
        self.out(f"step {index} ({narrate.TOOL_DID.get(step.tool, step.tool)}):")
        for line in narrate.relate_lines(step.statements):
            self.out(f"  {line}")
        self.out(
            f"  Paste a statement into a Relate shell opened on {self.toolbox.memory} "
            "(stop this session first: one connection per file)."
        )

    def do_memory(self, _: str = "") -> None:
        for line in narrate.memory_lines(
            live.summary(self.toolbox.ledger.conn), str(self.toolbox.memory)
        ):
            self.out(line)

    def do_change(self, statement: str = "") -> None:
        if not self.working_copy:
            self.out(
                "/change writes to the data, so it only runs on the session's own copy of the "
                "demo data. Your store is opened read-only and is never written."
            )
            return
        if statement:
            rows = self.toolbox.change_data(lambda conn: live.apply(conn, statement))
            self.out(f"applied to {self.toolbox.store}: {narrate.value(rows[:5])}")
        else:
            change = self.tour.change if self.tour else None
            if change is None or change.name not in CHANGES:
                self.out("No prepared change for this data. Pass a write statement: /change CYPHER")
                return
            said = self.toolbox.change_data(CHANGES[change.name])
            for text in (f"change to the data ({self.toolbox.store}): {change.says}", f"  {said}"):
                for line in narrate.wrap(text, narrate.WIDTH, "  "):
                    self.out(line)
        self.out("  The memory was not told. Ask again and see what it does with what it stored.")

    def do_correct(
        self, wrong: str = "", when: tuple[tuple[str, str], ...] = (), scope: str = ""
    ) -> None:
        try:
            given, team, wrong = readings.scope_of(wrong)
        except ValueError as error:
            self.out(f"shuttle: {error}")
            return
        scope = scope or given
        last = self._last_answered(stored=True)
        if last is None:
            self.out(
                "/correct needs an answer that came from a stored query, or a query the agent "
                "just taught. Ask a question first."
            )
            return
        query, question = self._stored_query(last)
        if not wrong:
            wrong = next((text for word, text in when if word in query), "")
        if not wrong:
            self.out("Say what is wrong with it: /correct TEXT")
            return
        self.out("")
        if scope == readings.EVERYONE:
            for line in narrate.wrap(
                f'the stored query for "{question}" is said to be wrong: {wrong}',
                narrate.WIDTH,
                "  ",
            ):
                self.out(line)
            self.ask(
                "you",
                f"Correct the stored query: {wrong}",
                message=CORRECTION.format(
                    template_id=last.template_id, question=question, query=query, wrong=wrong
                ),
            )
            return
        # a reading for one asker (or their team): the asker makes it, so it is theirs
        whose = self.who if scope == "me" else f"team {team or 'of ' + self.who}"
        for line in narrate.wrap(
            f'{self.who} reads "{question}" differently: {wrong}. The stored query stays '
            f"everyone else's; this reading is kept for {whose} only.",
            narrate.WIDTH,
            "  ",
        ):
            self.out(line)
        pinned = {"scope": scope, **({"team": team} if team else {})}
        self.toolbox.pinned["recall"] = pinned
        try:
            self.ask(
                self.who,
                f"For {whose}: {wrong}",
                message=CORRECTION_SCOPED.format(
                    template_id=last.template_id,
                    question=question,
                    query=query,
                    wrong=wrong,
                    scope=scope,
                    whose=whose,
                ),  # fmt: skip
            )
        finally:
            self.toolbox.pinned.pop("recall", None)
        if self.exchanges:
            self.corrections.add(id(self.exchanges[-1]))

    def do_mcp(self, _: str = "") -> None:
        root = Path.cwd()
        store, memory = self.toolbox.store.resolve(), self.toolbox.memory.resolve()
        self.out("The same tools, the same memory, from an MCP client. Quit this session first")
        self.out("(one Relate file admits one open connection), then, for Claude Code:")
        self.out(
            f"  claude mcp add shuttle -- uv run --directory {root} shuttle mcp "
            f"--store {store} --ledger {memory}"
        )
        self.out("Example prompts are in docs/mcp.md.")

    # ------------------------------------------------------------------ helpers

    def _last_answered(self, stored: bool = False) -> Exchange | None:
        for exchange in reversed(self.exchanges):
            if id(exchange) in self.corrections:  # a correction is not an answer to correct
                continue
            if stored and exchange.template_id and exchange.who != "you":
                return exchange
            if not stored and exchange.answer_id:
                return exchange
        return None

    @staticmethod
    def _stored_query(exchange: Exchange) -> tuple[str, str]:
        """The text of the stored query behind an exchange and the question it was stored for."""
        served = exchange.last("ask", "answered")
        if served and served.data and served.data.get("template_id") == exchange.template_id:
            stored_for = str(served.data.get("stored_for") or "")
            if not stored_for:  # the reading quotes the question, with today's values in it
                reading = str(served.data.get("reading", ""))
                stored_for = reading.split('"')[1] if reading.count('"') >= 2 else exchange.question
            return str(served.data.get("query", "")), stored_for
        taught = exchange.last("remember", "remembered")
        for step in exchange.steps:
            if (
                taught
                and step.tool == "run"
                and (step.data or {}).get("answer_id") == (taught.data or {}).get("answer_id")
            ):
                return " ".join(str(step.args.get("query", "")).split()), exchange.question
        return "", exchange.question


class _Metered:
    """The toolbox as the agent loop sees it: a tool call is not started once the session has
    spent its budget (a model turn may have crossed it), so it comes back as an error step."""

    def __init__(self, shell: Shell):
        self.shell = shell
        self.tools = shell.toolbox.tools

    def call(self, name: str, args: dict[str, Any], who: str = "", since: float = 0.0) -> Step:
        if self.shell.budget_reached():
            return Step(name, dict(args), None, OVER_BUDGET, True)
        return self.shell.toolbox.call(name, args, who, since)
