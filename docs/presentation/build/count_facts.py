"""Count the numbers that README.md and the slides quote, from a copy of the platform database.

    python -X utf8 docs/presentation/build/count_facts.py [data/platform/episodes.sqlite]

The database is copied into memory first (sqlite3 backup API, opened read-only), so a running
platform is never touched. Paste the output into FACTS in build_deck.js and into README.md.
"""
from __future__ import annotations

import collections
import json
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
src = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "data" / "platform" / "episodes.sqlite"
live = sqlite3.connect(f"file:{src.resolve().as_posix()}?mode=ro", uri=True)
db = sqlite3.connect(":memory:")
live.backup(db)
live.close()


def one(sql: str) -> int:
    return db.execute(sql).fetchone()[0]


SOLVED = "status IN ('OPTIMAL','FEASIBLE')"
checks = [json.loads(r[0] or "{}") for r in db.execute(f"SELECT verifier FROM results WHERE {SOLVED}")]
why = collections.Counter(tuple(k for k, v in (c.get("checks") or {}).items() if v.get("pass") is False)
                          for c in checks if not c.get("pass"))
configs = [json.loads(r[0] or "{}") for r in db.execute("SELECT initial_config FROM episodes")]
facts = {
    "counted_at": time.strftime("%Y-%m-%d %H:%M"),
    "episodes": one("SELECT COUNT(*) FROM episodes"),
    "by_operator": dict(db.execute("SELECT operator, COUNT(*) FROM episodes GROUP BY 1 ORDER BY 2 DESC")),
    "events": one("SELECT COUNT(*) FROM events"),
    "solves": one("SELECT COUNT(*) FROM results WHERE status != 'QUERY'"),
    "solved": len(checks),
    "all_checks_pass": sum(bool(c.get("pass")) for c in checks),
    "solved_but_not_passing": {" + ".join(k) or "?": n for k, n in why.items()},
    "processes": len({c.get("preset") for c in configs}),
    "cells": len({c.get("cell") for c in configs}),
    "entries": one("SELECT COUNT(*) FROM playbook"),
    "entries_naming_an_action": one("SELECT COUNT(*) FROM playbook WHERE action IS NOT NULL"),
    "entries_verified": one("SELECT COUNT(*) FROM playbook WHERE verified = 1"),
    "entries_avoid": one("SELECT COUNT(*) FROM playbook WHERE status = 'avoid'"),
    "cases": one("SELECT COUNT(*) FROM cases"),
    "docs": dict(db.execute("SELECT kind, COUNT(*) FROM knowledge_fts GROUP BY 1")),
    "probe_trials": dict(db.execute("SELECT outcome, COUNT(*) FROM precision_probes GROUP BY 1")),
    "probed_entries": one("SELECT COUNT(DISTINCT entry_id) FROM precision_probes"),
    "most_tried": [dict(zip(("id", "tried", "right", "lower_bound", "status", "action"), r)) for r in db.execute(
        "SELECT id, fired, correct, ROUND(precision_lb, 2), status, action FROM playbook"
        " WHERE action IS NOT NULL ORDER BY fired DESC LIMIT 6")],
    "best_lower_bound": [dict(zip(("id", "tried", "right", "lower_bound", "action"), r)) for r in db.execute(
        "SELECT id, fired, correct, ROUND(precision_lb, 2), action FROM playbook"
        " ORDER BY precision_lb DESC LIMIT 4")],
}
print(json.dumps(facts, ensure_ascii=False, indent=1))
