"""Conformance check (flow F13): the invariants of docs/flywheel-design.md §5.

    python -m cellgen_platform.check [--data DIR] [--json]

Exit code 1 when any invariant is violated. ``run(db)`` is what the flywheel,
``GET /api/platform/check`` and CI call. Every check is read-only and cheap
(plain SQL over the episode database plus a scan of the export files).

Invariants and how each is decided here:

1. Event-sourced state = the episode's final state. State is a fold over the
   events (``ActionService.state``), so the stored episode row must agree with
   what the events and results say. Checked: event ``seq`` is 1..n with no
   gaps; every result row belongs to an event of the same episode; an open
   episode has no ``closed_at`` and a closed one has; no state-changing event
   (``action``/``rejected``) is recorded after the episode closed; ``success``
   needs a result the verifier passed (the verifier, not the operator, decides
   success); a case row's ``outcome`` equals the episode's status.
2. No test-split episode in knowledge evidence (``playbook.evidence``, COUNT
   rows of ``playbook_log``), ``cases``, predictor samples (a
   ``predictor_samples`` table, when one exists) or training exports
   (``<data>/exports/**/*.jsonl`` and manifests; files or folders named
   ``eval``/``test`` are evaluation sets and are skipped).
3, 4. Reserved in the design.
5. Counters equal the COUNT rows of ``playbook_log`` (``helpful``/``harmful``
   by verdict, everything else ``neutral``), counting the rows of entries that
   were MERGEd into the entry; and one entry is counted at most once per
   episode per source (``solve`` from the verifier, ``reflector`` tags).
6. Every ``active`` entry cites at least one verified episode (an episode with
   a result the verifier passed); when the explicit tier's precision columns
   exist, an active *action* entry's ``precision_lb`` meets the threshold
   (``settings.precision_min``, else ``CELLGEN_PRECISION_MIN``, else 0.8).
7. No confidential episode reaches an exit: export files, the messages of
   ``cloud_model`` episodes, or (when ``brief_log`` and ``playbook.data_class``
   exist) the briefing of a ``cloud_model`` episode; and no confidential
   episode is operated by ``cloud_model``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from cellgen_platform.db import Database, loads

MAX_VIOLATIONS = 20
EP_RE = re.compile(r"\bep_[0-9a-f]{10}\b")
NAMES = {
    1: "事件重建的狀態等於 episode 最終狀態",
    2: "test split 不進知識、案例、預測器樣本、匯出",
    5: "條目計數等於 COUNT 紀錄，每集最多算一次",
    6: "已驗證條目有驗證過的證據且精確度夠",
    7: "機密資料不出現在匯出檔與雲端操作者",
}


class _Inv:
    def __init__(self, num: int):
        self.num = num
        self.count = 0
        self.violations: list[dict] = []

    def add(self, **v) -> None:
        self.count += 1
        if len(self.violations) < MAX_VIOLATIONS:
            self.violations.append(v)

    def view(self) -> dict:
        return {"id": self.num, "name": NAMES[self.num], "ok": self.count == 0, "count": self.count,
                "violations": self.violations}


def _tables(db: Database) -> set[str]:
    return {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def _columns(db: Database, table: str) -> set[str]:
    return {r["name"] for r in db.query(f"PRAGMA table_info({table})")}


def _precision_min(settings) -> float:
    v = getattr(settings, "precision_min", None) if settings is not None else None
    if v is None:
        v = os.environ.get("CELLGEN_PRECISION_MIN", "0.8")
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.8


def _verified_episodes(db: Database) -> set[str]:
    return {r["episode_id"] for r in db.query(
        "SELECT DISTINCT episode_id FROM results WHERE json_valid(verifier)"
        " AND json_extract(verifier, '$.pass') = 1")}


# ---------------------------------------------------------------- invariants
def inv1(db: Database) -> _Inv:
    inv = _Inv(1)
    for r in db.query("SELECT episode_id, COUNT(*) n, MIN(seq) lo, MAX(seq) hi, COUNT(DISTINCT seq) d"
                      " FROM events GROUP BY episode_id"):
        if not (r["lo"] == 1 and r["hi"] == r["n"] and r["d"] == r["n"]):
            inv.add(episode=r["episode_id"], rule="seq", detail=f"seq {r['lo']}..{r['hi']} for {r['n']} events")
    for r in db.query("SELECT r.event_id, r.episode_id, e.episode_id AS ev_ep FROM results r"
                      " LEFT JOIN events e ON e.id = r.event_id"
                      " WHERE e.id IS NULL OR e.episode_id != r.episode_id"):
        inv.add(episode=r["episode_id"], rule="result_event", detail=f"result of event {r['event_id']} "
                f"belongs to {r['ev_ep'] or 'no event'}")
    for r in db.query("SELECT id, status, closed_at FROM episodes WHERE (status='open') != (closed_at IS NULL)"):
        inv.add(episode=r["id"], rule="closed_at", detail=f"status {r['status']}, closed_at {r['closed_at']}")
    for r in db.query("SELECT e.episode_id, e.seq, e.kind, e.action FROM events e JOIN episodes p ON p.id = e.episode_id"
                      " WHERE p.closed_at IS NOT NULL AND e.kind IN ('action','rejected')"
                      " AND e.ts > p.closed_at + 1.0"):
        inv.add(episode=r["episode_id"], rule="after_close",
                detail=f"{r['kind']} {r['action']} at seq {r['seq']} after the episode closed")
    verified = _verified_episodes(db)
    for r in db.query("SELECT id FROM episodes WHERE status='success'"):
        if r["id"] not in verified:
            inv.add(episode=r["id"], rule="success_unverified", detail="status success without a verified result")
    for r in db.query("SELECT c.episode_id, c.outcome, p.status FROM cases c JOIN episodes p ON p.id = c.episode_id"
                      " WHERE c.outcome != p.status"):
        inv.add(episode=r["episode_id"], rule="case_outcome",
                detail=f"case says {r['outcome']}, episode says {r['status']}")
    return inv


def _export_files(exports: Path | None) -> list[Path]:
    if exports is None or not exports.is_dir():
        return []
    out = []
    for f in exports.rglob("*"):
        if not f.is_file():
            continue
        if f.suffix == ".jsonl" or (f.suffix == ".json" and "manifest" in f.name):
            out.append(f)
    return sorted(out)


def _is_eval(path: Path, exports: Path) -> bool:
    parts = [p.lower() for p in path.relative_to(exports).parts]
    return any(("eval" in p or p.startswith("test")) for p in parts)


def _ids_in_file(path: Path) -> set[str]:
    try:
        return set(EP_RE.findall(path.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return set()


def _parquet_episode_ids(folder: Path) -> set[str]:
    """Episode ids a parquet dump carries (any table with an id / episode_id column)."""
    try:
        import pyarrow.parquet as pq
    except Exception:
        return set()
    ids: set[str] = set()
    for f in folder.glob("*.parquet"):
        try:
            t = pq.read_table(f)
        except Exception:
            continue
        for col in ("episode_id", "id") if f.stem != "playbook" else ():
            if col in t.column_names:
                ids |= {str(x) for x in t.column(col).to_pylist() if x}
                break
    return ids


def inv2(db: Database, exports: Path | None) -> _Inv:
    inv = _Inv(2)
    test = {r["id"] for r in db.query("SELECT id FROM episodes WHERE split='test'")}
    if not test:
        return inv
    for r in db.query("SELECT id, evidence FROM playbook"):
        for ev in loads(r["evidence"], []) or []:
            if isinstance(ev, dict) and ev.get("episode") in test:
                inv.add(where="playbook.evidence", entry=r["id"], episode=ev["episode"])
    for r in db.query("SELECT entry_id, episode_id FROM playbook_log WHERE op='COUNT' AND episode_id IS NOT NULL"):
        if r["episode_id"] in test:
            inv.add(where="playbook_log", entry=r["entry_id"], episode=r["episode_id"])
    for r in db.query("SELECT episode_id FROM cases"):
        if r["episode_id"] in test:
            inv.add(where="cases", episode=r["episode_id"])
    tables = _tables(db)
    if "predictor_samples" in tables and "episode_id" in _columns(db, "predictor_samples"):
        for r in db.query("SELECT DISTINCT episode_id FROM predictor_samples"):
            if r["episode_id"] in test:
                inv.add(where="predictor_samples", episode=r["episode_id"])
    for f in _export_files(exports):
        if _is_eval(f, exports):
            continue
        for eid in sorted(_ids_in_file(f) & test):
            inv.add(where="export", file=str(f.relative_to(exports)), episode=eid)
    return inv


def inv5(db: Database) -> _Inv:
    inv = _Inv(5)
    logged: dict[str, Counter] = defaultdict(Counter)
    per_episode: Counter = Counter()
    for r in db.query("SELECT entry_id, episode_id, detail FROM playbook_log WHERE op='COUNT'"):
        d = loads(r["detail"], {}) or {}
        verdict = d.get("verdict")
        col = verdict if verdict in ("helpful", "harmful") else "neutral"
        logged[r["entry_id"]][col] += 1
        if r["episode_id"]:
            per_episode[(r["entry_id"], r["episode_id"], d.get("source") or "solve")] += 1
    # refine() folds a near-duplicate's counts into the entry it keeps.
    merged_into: dict[str, str] = {}
    for r in db.query("SELECT entry_id, detail FROM playbook_log WHERE op='MERGE' ORDER BY id"):
        into = (loads(r["detail"], {}) or {}).get("into")
        if into:
            merged_into[r["entry_id"]] = into

    def total(pid: str, seen: frozenset = frozenset()) -> Counter:
        c = Counter(logged.get(pid, Counter()))
        for src, dst in merged_into.items():
            if dst == pid and src not in seen:
                c.update(total(src, seen | {pid}))
        return c

    for r in db.query("SELECT id, helpful, harmful, neutral, status FROM playbook"):
        if r["status"] == "retired" and r["id"] in merged_into:
            continue                      # its counts now live on the entry it merged into
        c = total(r["id"])
        stored = (r["helpful"], r["harmful"], r["neutral"])
        counted = (c["helpful"], c["harmful"], c["neutral"])
        if stored != counted:
            inv.add(entry=r["id"], rule="counts", stored=list(stored), logged=list(counted))
    for (pid, eid, source), n in sorted(per_episode.items()):
        if n > 1:
            inv.add(entry=pid, rule="once_per_episode", episode=eid, source=source, times=n)
    return inv


def inv6(db: Database, settings=None) -> _Inv:
    inv = _Inv(6)
    verified = _verified_episodes(db)
    cols = _columns(db, "playbook")
    has_precision = "precision_lb" in cols
    bar = _precision_min(settings)
    logged = defaultdict(set)
    for r in db.query("SELECT entry_id, episode_id FROM playbook_log WHERE op='COUNT' AND episode_id IS NOT NULL"):
        logged[r["entry_id"]].add(r["episode_id"])
    sel = "id, action, evidence" + (", precision_lb" if has_precision else "")
    for r in db.query(f"SELECT {sel} FROM playbook WHERE status='active'"):
        cited = {ev.get("episode") for ev in loads(r["evidence"], []) or [] if isinstance(ev, dict)}
        cited |= logged.get(r["id"], set())
        if not (cited & verified):
            inv.add(entry=r["id"], rule="no_verified_evidence", detail=f"{len(cited - {None})} episodes cited, none verified")
        if has_precision and r["action"]:
            lb = r["precision_lb"]
            if lb is None or float(lb) < bar - 1e-9:
                inv.add(entry=r["id"], rule="precision", precision_lb=lb, threshold=bar)
    return inv


def inv7(db: Database, exports: Path | None) -> _Inv:
    inv = _Inv(7)
    secret = {r["id"] for r in db.query("SELECT id FROM episodes WHERE confidential=1")}
    for r in db.query("SELECT id FROM episodes WHERE confidential=1 AND operator='cloud_model'"):
        inv.add(where="operator", episode=r["id"], detail="confidential episode operated by cloud_model")
    if secret:
        for f in _export_files(exports):
            for eid in sorted(_ids_in_file(f) & secret):
                inv.add(where="export", file=str(f.relative_to(exports)), episode=eid)
        if exports is not None and exports.is_dir():
            for folder in sorted({p.parent for p in exports.rglob("*.parquet")}):
                for eid in sorted(_parquet_episode_ids(folder) & secret):
                    inv.add(where="export", file=str(folder.relative_to(exports)), episode=eid)
        for r in db.query("SELECT m.episode_id, m.seq, m.content, m.tool_calls FROM messages m"
                          " JOIN episodes p ON p.id = m.episode_id WHERE p.operator='cloud_model'"):
            text = (r["content"] or "") + (r["tool_calls"] or "")
            for eid in sorted(set(EP_RE.findall(text)) & secret):
                if eid != r["episode_id"]:
                    inv.add(where="cloud_message", episode=r["episode_id"], seq=r["seq"], leaked=eid)
    tables = _tables(db)
    if "brief_log" in tables and "data_class" in _columns(db, "playbook"):
        for r in db.query("SELECT b.episode_id, b.entry_id FROM brief_log b JOIN episodes p ON p.id = b.episode_id"
                          " JOIN playbook k ON k.id = b.entry_id"
                          " WHERE p.operator='cloud_model' AND k.data_class='confidential'"):
            inv.add(where="cloud_briefing", episode=r["episode_id"], entry=r["entry_id"])
    return inv


def run(db: Database, data_dir: Path | str | None = None, settings=None) -> dict:
    """All invariants. ``data_dir`` defaults to the database's folder (exports under it)."""
    if data_dir is None:
        data_dir = Path(db.path).parent if db.path != ":memory:" else None
    exports = Path(data_dir) / "exports" if data_dir is not None else None
    invs = []
    for fn, args in ((inv1, (db,)), (inv2, (db, exports)), (inv5, (db,)), (inv6, (db, settings)),
                     (inv7, (db, exports))):
        try:
            invs.append(fn(*args).view())
        except Exception as exc:  # a broken check is a failed check, never a crash
            num = int(fn.__name__[3:])
            invs.append({"id": num, "name": NAMES[num], "ok": False, "count": 1,
                         "violations": [{"rule": "check_error", "detail": repr(exc)}]})
    return {"ok": all(i["ok"] for i in invs), "invariants": invs}


def main(argv: list[str] | None = None) -> int:
    from cellgen_platform.config import Settings

    ap = argparse.ArgumentParser(prog="cellgen_platform.check", description="平台一致性檢查（不變式 1、2、5、6、7）")
    ap.add_argument("--data", type=Path, default=None, help="data folder (default: CELLGEN_PLATFORM_DATA)")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = ap.parse_args(argv)
    s = Settings()
    data = (args.data or s.data_dir).resolve()
    db_path = data / "episodes.sqlite"
    if not db_path.is_file():
        print(f"找不到資料庫：{db_path}", file=sys.stderr)
        return 2
    db = Database(db_path)
    try:
        report = run(db, data, settings=s)
    finally:
        db.close()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for i in report["invariants"]:
            mark = "OK  " if i["ok"] else "FAIL"
            print(f"{mark} 不變式 {i['id']}：{i['name']}（{i['count']} 筆）")
            for v in i["violations"][:5]:
                print(f"       {json.dumps(v, ensure_ascii=False)}")
        print("全部通過" if report["ok"] else "有違反，見上面")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
