"""Every promotion decision, from every gate, in one table.

A knowledge entry passing the precision gate, a predictor version beating the
active one, a fine-tuned model beating its base: each gate calls ``record`` so
the UI and the flywheel can show why something was (or was not) promoted.
See docs/flywheel-design.md.
"""

from __future__ import annotations

from cellgen_platform.db import Database, dumps, loads, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS promotions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    kind      TEXT NOT NULL,              -- knowledge | predictor | weights | ...
    subject   TEXT NOT NULL,              -- entry id, predictor version, weights version
    decision  TEXT NOT NULL,              -- promoted | rejected | retired | demoted | kept
    reason    TEXT NOT NULL DEFAULT '',
    metrics   TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS promotions_kind ON promotions(kind, ts);
"""


def ensure(db: Database) -> None:
    if getattr(db, "_promotions_ready", False):
        return
    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)
    db._promotions_ready = True


def record(db: Database, kind: str, subject: str, decision: str, reason: str = "",
           metrics: dict | None = None) -> int:
    ensure(db)
    cur = db.execute("INSERT INTO promotions (ts, kind, subject, decision, reason, metrics) VALUES (?,?,?,?,?,?)",
                     (now(), kind, str(subject), decision, reason, dumps(metrics or {})))
    return int(cur.lastrowid)


def recent(db: Database, kind: str | None = None, subject: str | None = None, limit: int = 100) -> list[dict]:
    ensure(db)
    cond, args = [], []
    if kind:
        cond.append("kind=?")
        args.append(kind)
    if subject:
        cond.append("subject=?")
        args.append(str(subject))
    where = f"WHERE {' AND '.join(cond)}" if cond else ""
    rows = db.query(f"SELECT * FROM promotions {where} ORDER BY id DESC LIMIT ?", (*args, int(limit)))
    for r in rows:
        r["metrics"] = loads(r["metrics"], {})
    return rows
