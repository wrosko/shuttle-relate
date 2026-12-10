"""The explorer's local web server: one static page and JSON endpoints.

Standard library only. It binds 127.0.0.1 and nothing else and has no authentication: it is
for the machine it runs on.

Read-only (no keys, or no data graph given): it answers GET only, and opens a memory store
read-only for the length of one request (a `.rl` file admits one open connection at a time,
so requests take a lock and the connection is closed before the response is sent).

Live (`shuttle.explorer.live`): one worker thread holds the stores open and runs every read
and every ask. Two POST endpoints exist, `/api/ask` and `/api/resolve`: JSON only, same origin
only. They write to the memory store through the pipeline and to nothing else.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from shuttle import findings, recall
from shuttle.errors import ShuttleError
from shuttle.explorer import views
from shuttle.explorer.live import Busy, CapReached, Live, LiveOff
from shuttle.findings.model import CANNOT_CHECK, Freshness
from shuttle.graph import blindspots, drift, explore
from shuttle.graph import findings as stored_findings
from shuttle.graph import weave as weaving
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import TemplateStore
from shuttle.graph.store import Connection, connect
from shuttle.pipeline import open_graph
from shuttle.providers import cache_write_premium_usd

HOST = "127.0.0.1"  # the only address the explorer ever binds
PAGE = "index.html"
MAX_BODY = 16 * 1024  # bytes of JSON a POST may carry
FINDINGS_CAP = 200  # findings the Findings page lists
# The page is one file with inline style and script; it may talk to this server and nothing else.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'"
)


class NotFound(ShuttleError):
    """The request names something the explorer does not have."""


@dataclass(frozen=True)
class StoreRef:
    """One memory store the explorer can show. `data` is the graph it answers questions
    about, when known: it allows a live (dry-run) drift check."""

    key: str
    label: str
    ledger: Path
    data: Path | None = None
    graph: str = ""
    change: str = ""  # the key of the store that holds this one's recorded schema change


@dataclass
class Explorer:
    """What the server serves: the stores, the demo steps (when started with --demo) and one
    lock so that only one connection is ever open."""

    stores: tuple[StoreRef, ...]
    demo_steps: tuple[Mapping[str, Any], ...] = ()
    tour: Mapping[str, Any] | None = None  # the recorded memory's tour (`shuttle ui --demo`)
    live: Live | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def asking(self) -> bool:
        """True when a live session holds the first store open on its worker thread."""
        return self.live is not None and self.live.enabled

    @contextmanager
    def reading(self, key: str) -> Iterator[tuple[StoreRef, Connection]]:
        store = self.store(key)
        if self.asking and store is self.stores[0]:  # already on the worker thread: its own
            yield store, self.live.session.ledger.conn
            return
        with self.lock:
            conn = connect(store.ledger, read_only=True)
            try:
                yield store, conn
            finally:
                conn.close()

    def store(self, key: str) -> StoreRef:
        for store in self.stores:
            if store.key == (key or self.stores[0].key):
                return store
        raise NotFound(f"no store named {key!r}")

    # ------------------------------------------------------------------ endpoints

    def get(self, path: str, query: Mapping[str, str]) -> Any:
        """The JSON for one GET. Raises NotFound for an unknown path or thing."""
        if path == "/api/live":
            return self.live.status() if self.live else Live(None).status()
        if path == "/api/progress":  # reads no store, so it answers while an ask is running
            return self.live.progress() if self.live else {"busy": False, "steps": []}
        handler = self._routes().get(path)
        if handler is None:
            raise NotFound(f"no such endpoint: {path}")
        if self.asking:  # the worker thread owns the connections
            return self.live.call(lambda: handler(query))
        return handler(query)

    def post(self, path: str, body: Mapping[str, Any]) -> Any:
        """One live action: ask a question, or choose between the readings of an ambiguous
        one. Raises LiveOff when this session cannot ask."""
        if path not in ("/api/ask", "/api/resolve"):
            raise NotFound(f"no such endpoint: {path}")
        if self.live is None:
            raise LiveOff(Live(None).why_off())
        caller = body.get("caller")
        caller = " ".join(caller.split())[:60] if isinstance(caller, str) else ""
        if path == "/api/ask":
            return self.live.ask(_text(body, "question"), caller)
        return self.live.resolve(_text(body, "answer_id"), _text(body, "choice"), caller)

    def _routes(self) -> dict[str, Callable[[Mapping[str, str]], Any]]:
        return {
            "/api/stores": self._stores,
            "/api/story": self._story,
            "/api/timeline": self._timeline,
            "/api/why": self._why,
            "/api/impact": self._impact,
            "/api/template": self._template,
            "/api/plan": self._plan,
            "/api/fields": self._fields,
            "/api/drift": self._drift,
            "/api/map": self._map,
            "/api/weave": self._weave,
            "/api/recall": self._recall,
            "/api/frontier": self._frontier,
            "/api/findings": self._findings,
            "/api/finding": self._finding,
            "/api/finding_freshness": self._finding_freshness,
        }

    def _stores(self, query: Mapping[str, str]) -> Any:
        return {
            "stores": [
                {"key": s.key, "label": s.label, "file": s.ledger.name,
                 "data": s.data.name if s.data else "", "change": s.change}
                for s in self.stores
            ],
            "demo_steps": list(self.demo_steps),
            "tour": dict(self.tour) if self.tour else None,
            "statements": explore.STATEMENTS,
        }  # fmt: skip

    def _story(self, query: Mapping[str, str]) -> Any:
        key = self.store(query.get("store", "")).key
        with self.reading(key) as (_, conn):
            events = views.timeline(_history(conn))["events"]
            first = next((e for e in events if e["path"] == "writers"), None)
            kept = explore.kept_as(conn, views.split_ref(first["id"])[1]) if first else []
            fields = explore.fields(conn)
            settled = views.disagreement(events)[1]
            settled_as = (
                explore.kept_as(conn, views.split_ref(events[settled]["id"])[1])
                if settled is not None
                else []
            )
            ran = views.first_taught(events)
            taught_as = (
                explore.kept_as(conn, views.split_ref(events[ran]["id"])[1])
                if ran is not None
                else []
            )
        change = self._change(key)
        out = views.story(events, kept, fields, change, settled_as, taught_as)
        return out | {"schema_change": change}

    def _change(self, but: str) -> dict[str, Any] | None:
        """The store that recorded this one's schema change: the one it names, else the first
        other store that holds one and is not another store's (the demo's changed copy)."""
        named = self.store(but).change
        taken = {s.change for s in self.stores if s.change}
        for store in self.stores:
            if store.key == but or (store.key != named if named else store.key in taken):
                continue
            with self.reading(store.key) as (_, conn):
                found = views.change(store.key, store.label, explore.drift_record(conn))
            if found:
                return found
        return None

    def _fields(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            fields = explore.fields(conn)
            standing = explore.definitions(conn)
        for item in fields:
            item["definitions"] = views.definitions_for(standing, [item["key"]])
        return {"fields": fields}

    def _weave(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            out = weave_of(conn)
        out["cypher"] = weaving.THREADS.strip()
        return out

    def _recall(self, query: Mapping[str, str]) -> Any:
        template_id = _need(query, "id")
        with self.reading(query.get("store", "")) as (_, conn):
            out = _found(lambda: recall.report(conn, template_id))
            out["evidence"] = [
                views.evidence_sentence(e.kind, e.by, e.note)
                for e in TemplateStore(conn, read_only=True).get(out["id"]).evidence
            ]
        out["opinion_cypher"] = weaving.SECOND_OPINION.strip()
        out["other_field_cypher"] = weaving.OTHER_FIELD.strip()  # finds a "field" opinion
        return out

    def _frontier(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (store, conn):
            names = weaving.graphs(conn) or explore.graph_names(conn)
            graph = store.graph or (names[0] if names else "")
            unread = weaving.unread(conn, graph)
            read = len(weaving.fields(conn))
            refused = weaving.refused(conn)
        return views.frontier(unread, read, refused) | {
            "cypher": weaving.UNREAD.strip(),
            "refused_cypher": weaving.REFUSED.strip(),
            "parameters": {"graph": graph},
        }

    # ------------------------------------------------------------------ findings

    def _findings_store(self, query: Mapping[str, str]) -> str:
        """The store the Findings page reads: the one the request names, else the first store
        that holds a finding ("" when none does)."""
        if query.get("store"):
            return self.store(query["store"]).key
        for store in self.stores:
            with self.reading(store.key) as (_, conn):
                try:
                    if stored_findings.graphs(conn):
                        return store.key
                except ShuttleError:
                    continue
        return ""

    def _findings(self, query: Mapping[str, str]) -> Any:
        """Every stored finding of one graph, newest first, without freshness (that runs
        queries: `/api/finding_freshness`, one finding at a time)."""
        key = self._findings_store(query)
        if not key:
            return {"store": "", "label": "", "graph": "", "findings": [], "capped": False}
        with self.reading(key) as (store, conn):
            names = stored_findings.graphs(conn)
            graph = store.graph if store.graph in names else (names[0] if names else "")
            found = findings.listed(Ledger(conn, read_only=True), graph, top=FINDINGS_CAP + 1)
        return {
            "store": key,
            "label": store.label,
            "graph": graph,
            "findings": [views.finding_row(f) for f in found[:FINDINGS_CAP]],
            "capped": len(found) > FINDINGS_CAP,
            "check": findings.FindingSettings().check_findings,  # rows whose freshness is asked for
        }

    def _finding(self, query: Mapping[str, str]) -> Any:
        """One finding: what it says, what it rests on, its flow, the paths from it to the
        fields its queries read (`highlight`: the nodes the graph view lights) and its
        freshness (left out with `check=0`). With `run`, the flow of one run again."""
        ref = _need(query, "id")
        key = self._findings_store(query)
        if not key:
            raise NotFound("no findings are stored")
        with self.reading(key) as (store, conn):
            ledger = Ledger(conn, read_only=True)
            trail = _found(lambda: findings.why(ledger, ref))
            finding = trail["finding"]
            near = {
                "replaced_by": [findings.get(ledger, i) for i in finding.superseded_by],
                "replaces": [findings.get(ledger, i) for i in finding.supersedes],
            }
            run = None
            if query.get("run"):
                run = _found(lambda: _run_again(ledger, finding, query["run"]))
            fresh = None if query.get("check") == "0" else self._freshness(store, ledger, finding)
        out = findings.why_dict(trail)
        out.update(
            store=key, label=store.label, run=run, freshness=fresh,
            highlight=views.finding_lights(trail["paths"]),
            **{
                name: [{"finding_id": f.id, "title": f.title, "by": f.by, "at": f.at} for f in rows]
                for name, rows in near.items()
            },
        )  # fmt: skip
        return out

    def _finding_freshness(self, query: Mapping[str, str]) -> Any:
        """Whether the rows under one finding are still what the data returns."""
        ref = _need(query, "id")
        key = self._findings_store(query)
        if not key:
            raise NotFound("no findings are stored")
        with self.reading(key) as (store, conn):
            ledger = Ledger(conn, read_only=True)
            finding = _found(lambda: findings.get(ledger, ref))
            fresh = self._freshness(store, ledger, finding)
        return {"store": key, "finding_id": finding.id, "freshness": fresh}

    def _freshness(self, store: StoreRef, ledger: Ledger, finding: Any) -> dict[str, Any]:
        """The queries under a finding run again, read-only, on the data store this memory
        store was built over. Opens the data store for the length of the call and closes it.
        When a live session already holds that file (on this thread), it uses the session's
        connection: a `.rl` file admits one. No data store, or one that cannot be opened,
        reads `cannot_check` with the reason."""

        def cannot(reason: str) -> dict[str, Any]:
            return findings.freshness_dict(Freshness(CANNOT_CHECK, (), reason))

        if store.data is None:
            return cannot("this store was opened without the data graph it was asked about")
        try:
            if self.asking and self.stores[0].data and _same_file(self.stores[0].data, store.data):
                return findings.freshness_dict(
                    findings.freshness(finding.id, self.live.session.graph, ledger)
                )
            graph = open_graph(store.data, finding.graph or store.graph or None, False)
        except ShuttleError as exc:
            return cannot("the data graph could not be read: " + " ".join(str(exc).split())[:160])
        try:
            return findings.freshness_dict(findings.freshness(finding.id, graph, ledger))
        except ShuttleError as exc:
            return cannot(" ".join(str(exc).split())[:200])
        finally:
            if graph.conn is not None:
                graph.conn.close()

    def _map(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            return views.memory_map(explore.counts(conn), explore.shape(conn))

    def _timeline(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            history = _history(conn)
        return views.timeline(history)

    def _why(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            found = _found(lambda: explore.why(conn, _need(query, "answer")))
            out = views.why(found, query["answer"])
            out["kept_as"] = explore.kept_as(conn, query["answer"])
            out["blind_spots"] = recall.answer_notes(conn, query["answer"])
            out["since_corrected"] = weaving.since_corrected(conn, query["answer"])
        out["sentences"] += views.reading_notes(out["blind_spots"], out["since_corrected"])
        out["cypher"] = explore.STATEMENTS["why"]
        out["parameters"] = {"answer_id": query["answer"]}
        return out

    def _impact(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (_, conn):
            found = _found(lambda: explore.element(conn, _need(query, "element")))
            out = views.impact(found)
            out["definitions"] = views.definitions_for(
                explore.definitions(conn), [found["element"]["key"]]
            )
        out["cypher"] = explore.STATEMENTS["impact"]
        out["parameters"] = {"graph": found["element"]["graph"], "name": found["element"]["name"]}
        return out

    def _template(self, query: Mapping[str, str]) -> Any:
        template_id = _need(query, "id")
        with self.reading(query.get("store", "")) as (_, conn):
            record = _found(lambda: TemplateStore(conn, read_only=True).get(template_id))
            context = explore.template_context(conn, template_id)
            standing = views.definitions_for(
                explore.definitions(conn), [e["key"] for e in context["elements"]]
            )
            ids = [views.ref("Template", template_id)]
            ids += [views.ref("SchemaElement", e["key"]) for e in context["elements"]]
            ids += [views.ref("Answer", s["answer"]) for s in context["served"]]
            ids += [views.ref("Decision", d["id"]) for d in context["rests_on"]]
            ids += [views.ref("Step", s) for s in context["steps"]]
        return {
            "highlight": list(dict.fromkeys(ids)),
            "id": template_id,
            "question": record.canonical_question,
            "reading": record.reading,
            "description": record.template.description,
            "cypher_text": record.template.text,
            "parameters": [
                {"name": p.name, "type": p.type, "owner": p.owner, "property": p.property,
                 "operator": p.operator, "example": p.example, "fixed": p.fixed}
                for p in record.parameters
            ],
            "trust": record.trust,
            "trust_reasons": list(record.trust_reasons),
            "status": record.status,
            "written_by": record.proposed_by.removeprefix("writer:").removeprefix("agent:"),
            "taught": record.proposed_by.startswith("agent:"),
            "checked": any(e.kind == "verified" for e in record.evidence),
            "definitions": standing,
            "at": record.at,
            "usage_count": record.usage_count,
            "reuse_count": record.reuse_count,
            "evidence": [
                {"kind": e.kind, "by": e.by, "note": e.note, "at": e.at,
                 "says": views.evidence_sentence(e.kind, e.by, e.note)}
                for e in record.evidence
            ],
            "served": [
                {**s, "params": json.loads(s["params"]) if s["params"] else {}}
                for s in context["served"]
            ],
            "elements": context["elements"],
            "rests_on": context["rests_on"],
            "approved_from": context.get("approved_from", []),
        }  # fmt: skip

    def _plan(self, query: Mapping[str, str]) -> Any:
        plan_id = _need(query, "id")
        with self.reading(query.get("store", "")) as (_, conn):
            found = _found(lambda: explore.plan(conn, plan_id))
            out = views.plan(found, plan_id)
        out["cypher"] = explore.STATEMENTS["plan"]
        out["parameters"] = {"plan_id": plan_id}
        return out

    def _drift(self, query: Mapping[str, str]) -> Any:
        with self.reading(query.get("store", "")) as (store, conn):
            out: dict[str, Any] = explore.drift_record(conn)
            # a live session holds the first store's data graph open: no second connection
            mine = self.asking and store is self.stores[0]
            out["live"] = None if mine else _live_check(store, conn)
        ids = [views.ref("SchemaElement", e["key"]) for e in out["retired"] + out["added"]]
        ids += [views.ref("Template", e["template"]) for e in out["demoted"]]
        ids += [views.ref("Evidence", e["id"]) for e in out["demoted"]]
        out["highlight"] = list(dict.fromkeys(ids))
        return out


def _same_file(a: Path, b: Path) -> bool:
    return a == b or a.resolve() == b.resolve()


def _run_again(ledger: Ledger, finding: Any, plan_id: str) -> dict[str, Any]:
    """One run again of a finding's flow, by its plan id. Only the runs the finding lists."""
    flow = finding.flow
    link = next((r for r in (flow.reworked if flow else ()) if r.plan_id == plan_id), None)
    if link is None:
        raise ShuttleError(f"finding {finding.id[:8]} has no run again {plan_id!r}")
    return {"by": link.by, "at": link.at, "changed": link.changed,
            "flow": findings.flow_dict(findings.flow_of(ledger, plan_id))}  # fmt: skip


def weave_of(conn: Connection) -> dict[str, Any]:
    """The weave of one memory store: three reads, shaped by `views.weave`."""
    threads, queries = weaving.threads(conn), weaving.queries(conn)
    filters = {q["id"]: q["filters"] for q in queries if q["filters"]}
    notes: dict[str, list[dict[str, Any]]] = {}
    if filters:
        specs = {
            t.id: {p.name: p.example for p in t.parameters}
            for t in TemplateStore(conn, read_only=True).list()
        }
        for row in threads:
            if row["query"] in filters:
                params = json.loads(row["params"]) if row["params"] else {}
                if row["kept_here"]:
                    params = {**specs.get(row["query"], {}), **params}
                notes[row["answer"]] = blindspots.notes(
                    filters[row["query"]], params, row["question"]
                )
    for template_id, wide in recall.noted(conn).items():  # notes on the stored query itself
        for row in threads:
            if row["query"] == template_id:
                notes[row["answer"]] = [*notes.get(row["answer"], ()), *wide]
    trust = {t.id: t.trust for t in TemplateStore(conn, read_only=True).list()}
    return views.weave(threads, queries, weaving.fields(conn), trust, notes)


def _history(conn: Connection) -> dict[str, Any]:
    """The ask history, with what a cold prompt cache added to each writer call."""
    history = explore.history(conn)
    for j in history["judgments"]:
        j["one_off_usd"] = (
            cache_write_premium_usd(j["model"] or "", j["cache_write_tokens"] or 0)
            if j["kind"] == "generate"
            else 0.0
        )
    return history


def _text(body: Mapping[str, Any], name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ShuttleError(f"missing text field: {name}")
    return value


def _need(query: Mapping[str, str], name: str) -> str:
    value = query.get(name, "")
    if not value:
        raise NotFound(f"missing parameter: {name}")
    return value


def _found(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except ShuttleError as exc:
        raise NotFound(str(exc)) from None


def _live_check(store: StoreRef, ledger: Connection) -> dict[str, Any] | None:
    """A dry-run drift check of the data graph against this memory store's latest snapshot.
    Reads only. None when the explorer was not given the data graph."""
    if store.data is None:
        return None
    names = explore.graph_names(ledger)
    graph = store.graph or (names[0] if len(names) == 1 else store.data.stem)
    try:
        data = connect(store.data, read_only=True)
    except ShuttleError as exc:
        return {"store": store.data.name, "problem": str(exc)}
    try:
        report = drift.check_drift(data, ledger, graph, dry_run=True)
    except ShuttleError as exc:
        return {"store": store.data.name, "problem": str(exc)}
    finally:
        data.close()
    return {
        "store": store.data.name,
        "graph": graph,
        "baseline": report.baseline,
        "changed": report.changed,
        "added": list(report.added),
        "removed": list(report.removed),
        "renames": [{"from": a, "to": b, "overlap": overlap} for a, b, overlap in report.renames],
        "would_demote": [
            {"template": d.template_id, "question": d.question, "gone": list(d.gone),
             "answers": d.answers}
            for d in report.demoted
        ],
    }  # fmt: skip


def page() -> bytes:
    """The shipped page: one HTML file with inline style and script."""
    return resources.files("shuttle.explorer").joinpath(PAGE).read_bytes()


def encode(payload: Any) -> bytes:
    """JSON for the wire. `<`, `>` and `&` are escaped as well, so no stored text can ever be
    read as markup, whatever a client does with the response."""
    text = json.dumps(payload, ensure_ascii=False, default=str)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return text.encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    server_version = "shuttle-explorer"
    explorer: Explorer  # set by `make_server`

    def do_GET(self) -> None:  # noqa: N802 (the base class's naming)
        if not self._local():
            self._send(HTTPStatus.FORBIDDEN, {"error": "the explorer answers local requests only"})
            return
        url = urlsplit(self.path)
        if url.path in ("/", "/index.html"):
            self._send(HTTPStatus.OK, page(), "text/html; charset=utf-8")
            return
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            payload = self.explorer.get(url.path, query)
        except NotFound as exc:
            self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except ShuttleError as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": " ".join(str(exc).split())})
        else:
            self._send(HTTPStatus.OK, payload)

    def _refuse(self) -> None:
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        self.send_header("Allow", "GET")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse  # noqa: N815

    def do_POST(self) -> None:  # noqa: N802
        """A live action. JSON only and same origin only: a page from anywhere else cannot
        send `application/json` here without a preflight, which is refused."""
        if not self._local():
            self._send(HTTPStatus.FORBIDDEN, {"error": "the explorer answers local requests only"})
            return
        path = urlsplit(self.path).path
        if path not in ("/api/ask", "/api/resolve"):
            self._refuse()
            return
        origin = self.headers.get("Origin") or ""
        if origin not in (f"http://{self.headers.get('Host')}",):
            self._send(HTTPStatus.FORBIDDEN, {"error": "same-origin requests only"})
            return
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        length = self.headers.get("Content-Length") or ""
        if kind != "application/json" or not length.isdigit() or int(length) > MAX_BODY:
            self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "send a small JSON object"})
            return
        try:
            body = json.loads(self.rfile.read(int(length)).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            self._send(HTTPStatus.BAD_REQUEST, {"error": "the body is not a JSON object"})
            return
        try:
            payload = self.explorer.post(path, body)
        except LiveOff as exc:
            self._send(HTTPStatus.FORBIDDEN, {"error": str(exc)})
        except Busy as exc:
            self._send(HTTPStatus.CONFLICT, {"error": str(exc)})
        except CapReached as exc:
            self._send(HTTPStatus.TOO_MANY_REQUESTS, {"error": str(exc)})
        except NotFound as exc:
            self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except ShuttleError as exc:
            self._send(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": " ".join(str(exc).split())})
        except Exception as exc:  # a failed model call must be one line, never a stack trace
            self._send(HTTPStatus.BAD_GATEWAY, {"error": f"the ask failed: {type(exc).__name__}"})
        else:
            self._send(HTTPStatus.OK, payload)

    def _local(self) -> bool:
        """Refuse a request whose Host is not this machine (a page elsewhere pointing a name
        at 127.0.0.1 must not be able to read the store through the browser)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in (HOST, "localhost")

    def _send(self, status: HTTPStatus, body: Any, kind: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else encode(body)
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # quiet: the terminal shows only the address


def make_server(explorer: Explorer, port: int = 8765) -> ThreadingHTTPServer:
    """A server for `explorer` on 127.0.0.1:`port` (0 picks a free port). Not started."""
    handler = type("Handler", (_Handler,), {"explorer": explorer})
    try:
        server = ThreadingHTTPServer((HOST, port), handler)
    except OSError as exc:
        raise ShuttleError(
            f"could not listen on {HOST}:{port} ({exc.strerror or exc}); pass another --port"
        ) from None
    server.daemon_threads = True
    return server
