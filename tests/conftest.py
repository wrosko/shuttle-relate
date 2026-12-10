"""Shared fixtures. Tests never use the network, a real key, or a store outside tmp_path."""

from __future__ import annotations

import os

import pytest
import relate

from shuttle.graph.ledger import Ledger

# Tests never load embedding weights; opt in with SHUTTLE_EMBEDDER unset and SHUTTLE_REAL_EMBED=1.
if os.environ.get("SHUTTLE_REAL_EMBED") != "1":
    os.environ["SHUTTLE_EMBEDDER"] = "hash"


@pytest.fixture(autouse=True)
def _no_checkout_env_file(monkeypatch):
    """A `.env` in the checkout (the README says to make one) must not reach a test."""
    monkeypatch.setattr("shuttle.config._source_root", lambda: None)


MOVIES = [
    """CREATE (keanu:Person:Actor {name: 'Keanu Reeves', born: 1964}),
              (carrie:Person:Actor {name: 'Carrie-Anne Moss', born: 1967}),
              (lana:Person {name: 'Lana Wachowski', born: 1965}),
              (matrix:Movie {title: 'The Matrix', released: 1999, genres: ['action', 'sci-fi'],
                             tagline: 'Welcome to the Real World'}),
              (speed:Movie {title: 'Speed', released: 1994, genres: ['action']}),
              (keanu)-[:ACTED_IN {roles: ['Neo'], billing: 1}]->(matrix),
              (carrie)-[:ACTED_IN {roles: ['Trinity'], billing: 2}]->(matrix),
              (keanu)-[:ACTED_IN {roles: ['Jack'], billing: 1}]->(speed),
              (lana)-[:DIRECTED]->(matrix)""",
]
COMMITS = [
    """CREATE (a:Author {handle: 'ada'}), (b:Author {handle: 'bo'}),
              (f1:File {path: 'src/app.py', extension: 'py'}),
              (f2:File {path: 'src/db.py', extension: 'py'}),
              (f3:File {path: 'README.md', extension: 'md'}),
              (a)-[:AUTHORED]->(c1:Commit {sha: 'c1', day: date('2024-01-05'), files_changed: 2,
                                           message: $long})-[:TOUCHED]->(f1),
              (c1)-[:TOUCHED]->(f2),
              (b)-[:AUTHORED]->(c2:Commit {sha: 'c2', day: date('2024-03-09'), files_changed: 1,
                                           message: 'Fix typo'})-[:TOUCHED]->(f3),
              (f1)-[:CO_CHANGED {times: 4}]->(f2)""",
]
SUPPORT = [
    """CREATE (acme:Customer {name: 'Acme', tier: 'gold', active: true, score: 4.5}),
              (zen:Customer {name: 'Zenith', tier: 'free', active: false, score: 2.25}),
              (t1:Ticket {key: 'T-1', status: 'open',
                          opened_at: localdatetime('2025-02-01T09:30:00')}),
              (t2:Ticket {key: 'T-2', status: 'closed',
                          opened_at: localdatetime('2025-02-03T14:00:00')}),
              (eng:Team {name: 'Engineering'}),
              (:Marker),
              (:Region {code: 'EU'}),
              (acme)-[:RAISED]->(t1), (zen)-[:RAISED]->(t2),
              (t1)-[:ASSIGNED_TO]->(eng), (acme)-[:ASSIGNED_TO]->(eng)""",
]
LONG_MESSAGE = "Refactor the storage layer so that " + "every write goes through one path " * 4


def build(path, statements, params=None):
    conn = relate.connect(database=str(path))
    for statement in statements:
        conn.execute(statement, params or {})
    conn.close()
    return path


@pytest.fixture
def movies_path(tmp_path):
    return build(tmp_path / "movies.rl", MOVIES)


@pytest.fixture
def commits_path(tmp_path):
    return build(tmp_path / "commits.rl", COMMITS, {"long": LONG_MESSAGE})


@pytest.fixture
def support_path(tmp_path):
    return build(tmp_path / "support.rl", SUPPORT)


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger.open(tmp_path / "ledger.rl")
    yield ledger
    ledger.close()
