"""Weight versions: what was trained, where it is served, and which one the agent uses.

Tables (created here, docs/flywheel-design.md §3):

* ``weights_versions`` one row per fine-tuned version (v1, v2, ...).
  status: training -> trained -> candidate (served, waiting for evaluation)
  -> promoted | rejected; failed if training or serving broke; active while
  it is the one in use.
* ``weights_active``   a single-row pointer to the version the agent uses.

Activation is a pointer, never a copy: ``Platform.chat_client()`` asks
``active()`` for the model name (and the server, if it is not Ollama).
"""

from __future__ import annotations

from cellgen_platform.db import Database, dumps, loads, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS weights_versions (
    version        TEXT PRIMARY KEY,
    name           TEXT NOT NULL DEFAULT '',
    base           TEXT NOT NULL DEFAULT '',
    adapter_path   TEXT NOT NULL DEFAULT '',
    ollama_model   TEXT,
    data_manifest  TEXT NOT NULL DEFAULT '{}',
    status         TEXT NOT NULL DEFAULT 'training',
    eval           TEXT NOT NULL DEFAULT '{}',
    created_at     REAL NOT NULL,
    served_at      REAL
);
CREATE TABLE IF NOT EXISTS weights_active (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    version        TEXT,
    activated_at   REAL
);
"""
# Added after the first schema: where a non-Ollama server listens, the training summary, the tool-call check.
EXTRA_COLUMNS = {"serve_url": "TEXT", "train": "TEXT NOT NULL DEFAULT '{}'", "note": "TEXT NOT NULL DEFAULT ''",
                 "serve_check": "TEXT NOT NULL DEFAULT '{}'"}
STATUSES = ("training", "trained", "candidate", "promoted", "rejected", "active", "failed")


class WeightsRegistry:
    def __init__(self, db: Database):
        self.db = db
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                db.execute(stmt)
        have = {r["name"] for r in db.query("PRAGMA table_info(weights_versions)")}
        for col, decl in EXTRA_COLUMNS.items():
            if col not in have:
                db.execute(f"ALTER TABLE weights_versions ADD COLUMN {col} {decl}")

    # ------------------------------------------------------------- versions
    def next_version(self) -> str:
        rows = self.db.query("SELECT version FROM weights_versions")
        nums = [int(r["version"][1:]) for r in rows if r["version"][:1] == "v" and r["version"][1:].isdigit()]
        return f"v{max(nums, default=0) + 1}"

    def create(self, *, name: str, base: str, adapter_path: str = "", data_manifest: dict | None = None,
               status: str = "training", version: str | None = None) -> dict:
        with self.db.transaction() as db:
            v = version or self.next_version()
            db.execute("INSERT INTO weights_versions (version, name, base, adapter_path, data_manifest, status,"
                       " created_at) VALUES (?,?,?,?,?,?,?)",
                       (v, name, base, adapter_path, dumps(data_manifest or {}), status, now()))
        return self.get(v)

    def update(self, version: str, **fields) -> dict:
        allowed = {"name", "base", "adapter_path", "ollama_model", "data_manifest", "status", "eval",
                   "served_at", "serve_url", "train", "note", "serve_check"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"unknown fields {sorted(bad)}")
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(f"unknown status {fields['status']}")
        self.get(version)
        sets, args = [], []
        for k, v in fields.items():
            sets.append(f"{k}=?")
            args.append(dumps(v) if isinstance(v, (dict, list)) else v)
        if sets:
            self.db.execute(f"UPDATE weights_versions SET {', '.join(sets)} WHERE version=?", (*args, version))
        return self.get(version)

    def get(self, version: str) -> dict:
        row = self.db.one("SELECT * FROM weights_versions WHERE version=?", (version,))
        if row is None:
            raise KeyError(f"沒有這個權重版本：{version}")
        return self._decode(row)

    def list(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM weights_versions ORDER BY created_at DESC")
        active = self.active_version()
        return [self._decode(r) | {"active": r["version"] == active} for r in rows]

    def _decode(self, row: dict) -> dict:
        out = dict(row)
        for k in ("data_manifest", "eval", "train", "serve_check"):
            out[k] = loads(out.get(k), {}) or {}
        return out

    # -------------------------------------------------------------- active
    def active_version(self) -> str | None:
        row = self.db.one("SELECT version FROM weights_active WHERE id=1")
        return row["version"] if row and row["version"] else None

    def active(self) -> dict | None:
        """The active version's row (model name and, for a non-Ollama server, its URL), or None."""
        v = self.active_version()
        if not v:
            return None
        try:
            row = self.get(v)
        except KeyError:
            return None
        return row if row.get("ollama_model") else None

    def active_model(self) -> str | None:
        row = self.active()
        return row["ollama_model"] if row else None

    def activate(self, version: str) -> dict:
        row = self.get(version)
        if not row.get("ollama_model"):
            raise ValueError(f"{version} 還沒有部署成模型，請先執行 serve")
        if row["status"] in ("failed", "training"):
            raise ValueError(f"{version} 的狀態是 {row['status']}，不能啟用")
        prev = self.active_version()
        with self.db.transaction() as db:
            if prev and prev != version:
                db.execute("UPDATE weights_versions SET status='promoted' WHERE version=? AND status='active'", (prev,))
            db.execute("INSERT INTO weights_active (id, version, activated_at) VALUES (1, ?, ?)"
                       " ON CONFLICT(id) DO UPDATE SET version=excluded.version, activated_at=excluded.activated_at",
                       (version, now()))
            db.execute("UPDATE weights_versions SET status='active' WHERE version=?", (version,))
        return self.get(version) | {"active": True}

    def deactivate(self) -> str | None:
        prev = self.active_version()
        with self.db.transaction() as db:
            db.execute("INSERT INTO weights_active (id, version, activated_at) VALUES (1, NULL, ?)"
                       " ON CONFLICT(id) DO UPDATE SET version=NULL, activated_at=excluded.activated_at", (now(),))
            if prev:
                db.execute("UPDATE weights_versions SET status='promoted' WHERE version=? AND status='active'", (prev,))
        return prev
