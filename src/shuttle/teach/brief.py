"""The brief a calling agent gets on a miss: the slice of the schema its question is about,
the join routes between the labels it mentions, where the names it uses are stored, and the
nearest stored queries as examples.

The slice comes from the memory graph: a full-text search over the schema elements (their
names, meanings and sampled values) and the elements the nearest stored queries use. Nothing
is hidden: labels outside the slice are still listed by name, and the whole schema comes back
when the search finds too little to narrow it.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from typing import Any

from shuttle import matchlog
from shuttle.contracts import APPROVED, SchemaSummary, TemplateRecord
from shuttle.errors import ProviderError, RegistryError, StoreError
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP
from shuttle.providers.base import Provider
from shuttle.targets import stored_values
from shuttle.teach.model import Brief, Example, JoinPath, TeachSettings

Hit = tuple[str, str, float]  # (kind, name, score) of a schema element


def rank_labels(
    schema: SchemaSummary, hits: Sequence[Hit], used: Sequence[str] = (), floor: float = 0.0
) -> tuple[str, ...]:
    """Labels the question is about, best first. A label scores by its own hit, by hits on
    its properties, by hits on relationship types that touch it, and by being used in a
    nearby stored query (`used`: element names as templates list them). Labels scoring under
    `floor` times the best label's score are dropped. Pure."""
    labels = set(schema.labels)
    score: dict[str, float] = {}

    def add(label: str, amount: float) -> None:
        if label in labels:
            score[label] = score.get(label, 0.0) + amount

    def touch(rel_type: str, amount: float) -> None:
        rel = schema.relationship(rel_type)
        for start, end in rel.endpoints if rel is not None else ():
            add(start, amount)
            add(end, amount)

    top = max((s for _, _, s in hits), default=1.0) or 1.0
    for kind, name, raw in hits:
        s = raw / top
        if kind == LABEL:
            add(name, s)
        elif kind == RELATIONSHIP:
            touch(name, 0.6 * s)
        elif kind == PROPERTY:
            owner = name.rsplit(".", 1)[0]
            if owner in labels:
                add(owner, 0.7 * s)
            else:
                touch(owner, 0.4 * s)
    for name in used:
        owner = name.split(".", 1)[0]
        if owner in labels:
            add(owner, 0.5)
    best = max(score.values(), default=0.0)
    kept = [label for label in score if score[label] >= floor * best]
    return tuple(sorted(kept, key=lambda label: (-score[label], label)))


def pattern(labels: Sequence[str], hops: Sequence[tuple[str, str, str]]) -> str:
    """A path over the schema map as a Cypher pattern, each hop in the data's direction."""
    out = f"(:{labels[0]})"
    for index, (start, rel_type, _end) in enumerate(hops):
        forward = start == labels[index]
        out += f"-[:{rel_type}]->" if forward else f"<-[:{rel_type}]-"
        out += f"(:{labels[index + 1]})"
    return out


def slice_schema(
    schema: SchemaSummary, labels: Sequence[str]
) -> tuple[SchemaSummary, SchemaSummary]:
    """(the slice, the rest): the chosen labels with the relationships among them, and every
    other label with the relationships that leave the slice. Pure."""
    chosen = set(labels)
    inside, outside = [], []
    for rel in schema.relationships:
        within = tuple(p for p in rel.endpoints if p[0] in chosen and p[1] in chosen)
        beyond = tuple(p for p in rel.endpoints if p not in within)
        if within:
            inside.append(dataclasses.replace(rel, endpoints=within))
        if beyond:
            outside.append(dataclasses.replace(rel, endpoints=beyond))
    part = dataclasses.replace(
        schema,
        nodes=tuple(n for n in schema.nodes if n.label in chosen),
        relationships=tuple(inside),
    )
    rest = dataclasses.replace(
        schema,
        nodes=tuple(n for n in schema.nodes if n.label not in chosen),
        relationships=tuple(outside),
    )
    return part, rest


def example(record: TemplateRecord, servable: bool) -> Example:
    params = tuple((p.name, p.example) for p in record.parameters)
    note = "" if servable else "unverified: an agent wrote it and nothing has confirmed it"
    return Example(
        record.id, record.canonical_question, record.template.text, params, record.trust, note
    )


def names_in(question: str) -> tuple[str, ...]:
    """Words of the question that look like names or ids: capitalised words after the first
    word, and words mixing letters with digits. Pure."""
    words = re.findall(r"[A-Za-z0-9][\w-]*", question)
    out = [
        w for i, w in enumerate(words)
        if len(w) >= 3
        and ((i > 0 and w[0].isupper())
             or (any(ch.isdigit() for ch in w) and any(ch.isalpha() for ch in w)))
    ]  # fmt: skip
    return tuple(dict.fromkeys(out))


LOOSE_KEPT = 6


def _whole(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])")


def _as_name(value: Any, question: str) -> bool:
    """Does the question write this value as a name (capitalised, or with a digit)?"""
    found = _whole(str(value)).search(question.lower())
    if found is None:
        return False
    written = question[found.start() : found.end()]
    return written[:1].isupper() or any(ch.isdigit() for ch in written)


def listed_values(
    question: str, schema: SchemaSummary, labels: Sequence[str]
) -> tuple[tuple[tuple[str, Any], ...], tuple[tuple[str, Any], ...]]:
    """Coded values the question uses, as ("Label.property", value) pairs: (names, words).
    Only text properties whose every value the schema lists are read. Names: the value
    contains one of the question's name-like words, or the question writes it as a name.
    Words: the value occurs in the question in lower case ("overdue"). Pure."""
    text = question.lower()
    terms = [_whole(t) for t in names_in(question)]
    names: list[tuple[str, Any]] = []
    words: list[tuple[str, Any]] = []
    for label in labels:
        node = schema.node(label)
        for prop in node.properties if node is not None else ():
            if prop.type != "STRING" or not prop.values_complete:
                continue
            for value in prop.values:
                shown = str(value).lower()
                if len(shown) < 3:
                    continue
                pair = (f"{label}.{prop.name}", value)
                if any(t.search(shown) for t in terms) or _as_name(value, question):
                    names.append(pair)
                elif _whole(shown).search(text):
                    words.append(pair)
    return tuple(names), tuple(words)


def mentioned_values(
    question: str, handle: Any, schema: SchemaSummary, labels: Sequence[str], limit: int
) -> tuple[tuple[tuple[str, Any], ...], ...]:
    """Where what the question mentions is stored, as ("Label.property", stored value) pairs
    in three groups: (names, words, loose). Names: a stored or listed value the question
    writes as a name. Words: one it uses in lower case. Loose: for a name-like word
    (`names_in`) nothing covers, the few shortest stored values that contain it as a whole
    word. `labels` gives the search order; at most `limit` properties are read."""
    fields = [
        (label, prop.name)
        for label in labels
        for prop in (schema.node(label).properties if schema.node(label) is not None else ())
        if prop.type == "STRING" and not prop.values_complete
    ][:limit]

    def look(terms: tuple[str, ...], text: str) -> list[tuple[str, Any]]:
        out: list[tuple[str, Any]] = []
        for label, name in fields:
            try:
                values = stored_values(handle, "node", label, name, text, terms, limit=3)
            except StoreError:
                continue
            out.extend((f"{label}.{name}", value) for value in values)
        return out

    listed_names, listed_words = listed_values(question, schema, labels)
    # a coded value only one property lists ("overdue") says which label is meant, as a name does
    holders: dict[str, int] = {}
    for _field, value in listed_words:
        holders[str(value).lower()] = holders.get(str(value).lower(), 0) + 1
    only = tuple(p for p in listed_words if holders[str(p[1]).lower()] == 1)
    listed_names = (*listed_names, *only)
    listed_words = tuple(p for p in listed_words if p not in only)
    stored = look((), question)
    names = [*listed_names, *(p for p in stored if _as_name(p[1], question))]
    words = [*listed_words, *(p for p in stored if p not in names)]
    covered = " ".join(str(value).lower() for _, value in names)
    wanted = tuple(t for t in names_in(question) if t.lower() not in covered)
    loose: list[tuple[str, Any]] = []
    if wanted:
        whole = [_whole(t) for t in wanted]
        loose = [
            pair for pair in look(wanted, "")
            if pair not in stored and any(w.search(str(pair[1]).lower()) for w in whole)
        ]  # fmt: skip
        loose.sort(key=lambda pair: (len(str(pair[1])), pair[0]))
    return tuple(names), tuple(words), tuple(loose[:LOOSE_KEPT])


def build_brief(
    question: str,
    graph: Any,  # shuttle.pipeline.Graph
    ledger: Ledger,
    provider: Provider,
    settings: TeachSettings | None = None,
) -> Brief:
    """Search the memory graph for what the question is about and assemble the brief. Reads
    only; a memory store without the schema map or the indexes yields the whole schema."""
    settings = settings or TeachSettings()
    schema: SchemaSummary = graph.schema
    conn = ledger.conn
    try:
        hits: tuple[Hit, ...] = memory.search_elements(conn, schema.graph, question)
    except RegistryError:
        hits = ()
    examples: list[Example] = []
    used: list[str] = []
    try:
        state = retrieval.index_state(conn)
        if state["fulltext"] and state["indexed"]:
            qvec = None
            model = getattr(provider, "embedding_model", None)
            if state["vector"] and state["embedding_model"] == model and model:
                qvec = provider.embed([question])[0]
                phrased = memory.phrasing_state(conn)
                if not phrased["vector"] or phrased["embedding_model"] not in (None, model):
                    qvec = None
            if memory.phrasing_state(conn)["fulltext"]:
                store = TemplateStore(conn, read_only=True)
                ranked = memory.search_templates(
                    conn, schema.graph, question, qvec, servable_only=False,
                    top=settings.examples, purpose=matchlog.BRIEF_EXAMPLES,
                )  # fmt: skip
                for template_id, _score in ranked:
                    record = store.get(template_id)
                    examples.append(example(record, record.status == APPROVED))
                    used.extend(record.template.uses)
    except (RegistryError, ProviderError, AttributeError):
        examples, used = [], []
    ranked_labels = rank_labels(schema, hits, used, settings.label_floor)
    values: tuple[tuple[str, Any], ...] = ()
    if settings.values:  # a label that stores a name the question uses leads the slice
        order = (*ranked_labels, *(n for n in schema.labels if n not in ranked_labels))
        names, words, loose = mentioned_values(
            question, graph.handle, schema, order, settings.value_properties
        )
        named = tuple(dict.fromkeys(field.split(".", 1)[0] for field, _ in names))
        about = {*ranked_labels, *named}
        values = (*names, *(w for w in words if w[0].split(".", 1)[0] in about), *loose)
        ranked_labels = (*named, *(n for n in ranked_labels if n not in named))
    focus = ranked_labels[: settings.path_labels]
    pairs = [(a, b) for i, a in enumerate(focus) for b in focus[i + 1 :]]
    try:
        routes = memory.join_paths(conn, schema.graph, pairs)
    except RegistryError:
        routes = ()
    paths = tuple(
        JoinPath(r["start"], r["end"], pattern(r["labels"], r["hops"]), len(r["hops"]))
        for r in routes
    )
    chosen = list(ranked_labels[: settings.slice_labels])
    for route in routes:  # the labels a join passes through belong to the slice
        chosen.extend(label for label in route["labels"] if label not in chosen)
    if not chosen or len(chosen) >= len(schema.labels):
        return Brief(
            schema.describe(), schema.labels, "", paths, values, tuple(examples),
            whole_schema=True,
        )  # fmt: skip
    part, rest = slice_schema(schema, chosen)
    return Brief(part.describe(), tuple(chosen), rest.compact(), paths, values, tuple(examples))
