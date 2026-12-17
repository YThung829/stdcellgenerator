"""The episode database: five layers, append-only, one SQLite file.

Layers (see docs/platform-system-analysis.md §4):

* ``episodes``  raw layer      -- the task, the initial model config, versions
* ``events``    event layer    -- every action / message / verdict, append-only
* ``results``   result layer   -- what a solving action produced, and its delta
* ``features``  feature layer  -- derived; can be rebuilt from the three above
* ``messages``  dialogue layer -- OpenAI-format chat + tool calls, ready for SFT

The knowledge tables (explicit brain) live in the same file so that every
playbook entry can be joined back to the episodes that are its evidence.

SQLite in WAL mode is enough for one user and a few agents; the interface is
plain SQL so moving to Postgres is a driver swap.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id              TEXT PRIMARY KEY,
    created_at      REAL NOT NULL,
    closed_at       REAL,
    operator        TEXT NOT NULL,
    task            TEXT NOT NULL DEFAULT '',
    goal            TEXT NOT NULL DEFAULT '',
    hindsight_goal  TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'open',
    outcome_note    TEXT NOT NULL DEFAULT '',
    split           TEXT NOT NULL DEFAULT 'train',
    confidential    INTEGER NOT NULL DEFAULT 0,
    initial_config  TEXT NOT NULL,
    versions        TEXT NOT NULL,
    parent_id       TEXT,
    tags            TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id      TEXT NOT NULL REFERENCES episodes(id),
    seq             INTEGER NOT NULL,
    ts              REAL NOT NULL,
    operator        TEXT NOT NULL,
    kind            TEXT NOT NULL,
    action          TEXT,
    action_version  INTEGER,
    params          TEXT NOT NULL DEFAULT '{}',
    config_after    TEXT,
    note            TEXT NOT NULL DEFAULT '',
    UNIQUE (episode_id, seq)
);
CREATE INDEX IF NOT EXISTS events_episode ON events(episode_id, seq);
CREATE TABLE IF NOT EXISTS results (
    event_id        INTEGER PRIMARY KEY REFERENCES events(id),
    episode_id      TEXT NOT NULL,
    status          TEXT NOT NULL,
    objective       REAL,
    walltime        REAL,
    metrics         TEXT NOT NULL DEFAULT '{}',
    delta           TEXT NOT NULL DEFAULT '{}',
    verifier        TEXT NOT NULL DEFAULT '{}',
    artifacts       TEXT NOT NULL DEFAULT '{}',
    layout          TEXT
);
CREATE INDEX IF NOT EXISTS results_episode ON results(episode_id);
CREATE TABLE IF NOT EXISTS features (
    event_id        INTEGER PRIMARY KEY,
    episode_id      TEXT NOT NULL,
    vector          TEXT NOT NULL,
    summary         TEXT NOT NULL,
    version         INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id      TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    ts              REAL NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL DEFAULT '',
    tool_calls      TEXT,
    tool_call_id    TEXT,
    name            TEXT,
    model           TEXT
);
CREATE INDEX IF NOT EXISTS messages_episode ON messages(episode_id, seq);

-- explicit brain -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS playbook (
    id              TEXT PRIMARY KEY,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    condition       TEXT NOT NULL,
    advice          TEXT NOT NULL,
    action          TEXT,
    conditions      TEXT NOT NULL DEFAULT '{}',
    helpful         INTEGER NOT NULL DEFAULT 0,
    harmful         INTEGER NOT NULL DEFAULT 0,
    neutral         INTEGER NOT NULL DEFAULT 0,
    evidence        TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'candidate',
    applies_to      TEXT NOT NULL DEFAULT '{}',
    source          TEXT NOT NULL DEFAULT 'reflector',
    lint_note       TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS playbook_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              REAL NOT NULL,
    entry_id        TEXT NOT NULL,
    op              TEXT NOT NULL,
    detail          TEXT NOT NULL DEFAULT '{}',
    episode_id      TEXT
);
CREATE TABLE IF NOT EXISTS cases (
    episode_id      TEXT PRIMARY KEY,
    created_at      REAL NOT NULL,
    cell            TEXT NOT NULL,
    preset          TEXT NOT NULL,
    vector          TEXT NOT NULL,
    summary         TEXT NOT NULL,
    actions         TEXT NOT NULL,
    outcome         TEXT NOT NULL,
    improvement     REAL
);
CREATE TABLE IF NOT EXISTS model_gaps (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              REAL NOT NULL,
    episode_id      TEXT NOT NULL,
    event_id        INTEGER,
    kind            TEXT NOT NULL,
    detail          TEXT NOT NULL,
    resolved        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS predictor_versions (
    version         INTEGER PRIMARY KEY,
    created_at      REAL NOT NULL,
    samples         INTEGER NOT NULL,
    metrics         TEXT NOT NULL,
    path            TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id              TEXT PRIMARY KEY,
    created_at      REAL NOT NULL,
    variant         TEXT NOT NULL,
    summary         TEXT NOT NULL DEFAULT '{}',
    episodes        TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'running'
);
-- constraint algebra: equivalence proofs and the 補積木 queue
CREATE TABLE IF NOT EXISTS block_proofs (
    id              TEXT PRIMARY KEY,
    spec_id         TEXT NOT NULL,
    builtin_id      TEXT NOT NULL,
    preset          TEXT NOT NULL,
    verdict         TEXT NOT NULL,          -- equivalent | different | vacuous | stopped
    cells           TEXT NOT NULL,          -- per-cell baseline / control / candidate
    created_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS primitive_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    primitive       TEXT NOT NULL,
    spec_id         TEXT,
    author          TEXT,
    episode_id      TEXT,
    created_at      REAL NOT NULL
);
-- full-text index over everything the explicit brain knows
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
    doc_id UNINDEXED, kind UNINDEXED, title, body, tokenize = 'trigram'
);
"""


class Database:
    """A thin, thread-safe wrapper: one connection, serialized writes."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def transaction(self):
        return _Tx(self)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _Tx:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self):
        self.db._lock.acquire()
        self.db._conn.execute("BEGIN")
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.db._lock.release()
        return False


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def loads(value, default=None):
    if value is None or value == "":
        return default
    return json.loads(value)


def now() -> float:
    return time.time()
