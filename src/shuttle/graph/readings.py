"""Readings: one wording, several stored queries, and who reads it which way.

    (:Template)-[:ALTERNATIVE_TO {by, note, scope, at}]->(:Template)
                         another reading of the wording the target answers, kept for some
                         askers. It never retires the target: everyone else keeps getting it.
    (:Agent)-[:READS_AS {by, note, at}]->(:Template)
    (:Team)-[:READS_AS {by, note, at}]->(:Template)
                         this asker (or every member of this team) reads the wording as this
                         stored query. The newest edge into a family counts.
    (:Agent)-[:MEMBER_OF {at}]->(:Team {name})

A family of readings is the stored queries joined by ALTERNATIVE_TO or CORRECTS, in either
direction. Its default (everyone's reading) is a member that has not been corrected and is
no alternative, or is one that later corrected another for everyone. A preference whose
stored query was corrected later follows CORRECTS to the query that replaced it, so a
correction for everyone never strands it.

Every statement takes its values as parameters. The writes add nodes and relationships and
change nothing else; nothing is deleted.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import relate

from shuttle.errors import LedgerError
from shuttle.graph.store import Connection, plain

# The stored queries that are another reading of some wording: the matcher leaves them out,
# and they are served only through `LOOKUP`.
ALTERNATIVES = """
MATCH (t:Template)-[:ALTERNATIVE_TO]->(:Template)
WHERE NOT EXISTS { (t)-[:CORRECTS]->(:Template) }
RETURN DISTINCT t.id AS id
"""

# Whose reading of one matched stored query to serve, in one traversal: the family of
# readings around it, the asker's own reading, the readings of the asker's teams, everyone's
# reading, and every reading someone holds (for "2 others read this as ...").
LOOKUP = """
MATCH (m:Template {id: $template_id})-[:ALTERNATIVE_TO|CORRECTS*0..8]-(r:Template)
WITH collect(DISTINCT r) AS family
RETURN
  COLLECT { MATCH (:Agent {name: $asker})-[c:READS_AS]->(:Template)
                  <-[:CORRECTS*0..8]-(t:Template)
            WHERE t IN family AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN t.id ORDER BY c.at DESC } AS yours,
  COLLECT { MATCH (:Agent {name: $asker})-[:MEMBER_OF]->(g:Team)-[c:READS_AS]->(:Template)
                  <-[:CORRECTS*0..8]-(t:Template)
            WHERE t IN family AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN {team: g.name, id: t.id} ORDER BY c.at DESC } AS teams,
  [t IN family WHERE (NOT EXISTS { (t)-[:ALTERNATIVE_TO]->(:Template) }
                      OR EXISTS { (t)-[:CORRECTS]->(:Template) })
                 AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) } | t.id] AS everyone,
  COLLECT { MATCH (h)-[c:READS_AS]->(:Template)<-[:CORRECTS*0..8]-(t:Template)
            WHERE (h:Agent OR h:Team) AND t IN family
              AND NOT EXISTS { (t)<-[:CORRECTS]-(:Template) }
            RETURN {holder: h.name, team: h:Team, id: t.id, at: c.at} ORDER BY c.at } AS held,
  [t IN family | {id: t.id, question: t.canonical, at: t.at,
                  alternative: EXISTS { (t)-[:ALTERNATIVE_TO]->(:Template) }
                               AND NOT EXISTS { (t)-[:CORRECTS]->(:Template) },
                  retired: EXISTS { (t)<-[:CORRECTS]-(:Template) }}] AS family,
  COLLECT { MATCH (a:Template)-[x:ALTERNATIVE_TO]->(:Template) WHERE a IN family
            RETURN {id: a.id, note: x.note, by: x.by} ORDER BY x.at } AS notes
"""

_LINK_ALTERNATIVE = """
MATCH (new:Template {id: $new}), (old:Template {id: $old})
MERGE (new)-[x:ALTERNATIVE_TO]->(old)
ON CREATE SET x.by = $by, x.note = $note, x.scope = $scope, x.at = $at
"""
_PREFER_AGENT = """
MATCH (t:Template {id: $id})
MERGE (h:Agent {name: $name})
CREATE (h)-[:READS_AS {by: $by, note: $note, at: $at}]->(t)
"""
_PREFER_TEAM = """
MATCH (t:Template {id: $id})
MERGE (h:Team {name: $name})
CREATE (h)-[:READS_AS {by: $by, note: $note, at: $at}]->(t)
"""
_JOIN = """
MERGE (a:Agent {name: $agent})
MERGE (g:Team {name: $team})
MERGE (a)-[m:MEMBER_OF]->(g)
ON CREATE SET m.at = $at
"""
_TEAMS = """
MATCH (:Agent {name: $agent})-[m:MEMBER_OF]->(g:Team)
RETURN g.name AS team ORDER BY m.at DESC
"""
_MEMBERS = """
MATCH (a:Agent)-[:MEMBER_OF]->(:Team {name: $team})
RETURN a.name AS name ORDER BY name
"""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return plain(conn.execute(statement, params).data())
    except relate.Error as exc:
        raise LedgerError(f"memory statement failed: {exc}") from None


def alternatives(conn: Connection) -> set[str]:
    """Ids of the stored queries that are another reading of some wording."""
    return {row["id"] for row in _run(conn, ALTERNATIVES)}


def lookup(conn: Connection, template_id: str, asker: str) -> dict[str, Any]:
    """The family of readings around one stored query and who holds which (`LOOKUP`)."""
    rows = _run(conn, LOOKUP, template_id=template_id, asker=asker or "")
    if not rows:
        return {"yours": [], "teams": [], "everyone": [], "held": [], "family": [], "notes": []}
    return rows[0]


def link_alternative(
    conn: Connection, new_id: str, old_id: str, *, by: str, note: str, scope: str
) -> None:
    """Record that `new_id` is another reading of what `old_id` answers. Idempotent."""
    _run(conn, _LINK_ALTERNATIVE, new=new_id, old=old_id, by=by, note=note, scope=scope,
         at=_now())  # fmt: skip


def prefer(
    conn: Connection, template_id: str, *, agent: str = "", team: str = "", by: str, note: str
) -> None:
    """Record that an agent, or a team, reads a wording as this stored query."""
    if bool(agent) == bool(team):
        raise LedgerError("a reading belongs to one agent or one team")
    statement, name = (_PREFER_AGENT, agent) if agent else (_PREFER_TEAM, team)
    _run(conn, statement, id=template_id, name=name, by=by, note=note, at=_now())


def join_team(conn: Connection, agent: str, team: str) -> None:
    """Record that an agent belongs to a team. Idempotent."""
    if agent and team:
        _run(conn, _JOIN, agent=agent, team=team, at=_now())


def teams_of(conn: Connection, agent: str) -> list[str]:
    """The teams an agent belongs to, the one it joined last first."""
    return [row["team"] for row in _run(conn, _TEAMS, agent=agent)]


def members(conn: Connection, team: str) -> list[str]:
    return [row["name"] for row in _run(conn, _MEMBERS, team=team)]
