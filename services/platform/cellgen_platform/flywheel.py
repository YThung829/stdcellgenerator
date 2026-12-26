"""The flywheel orchestrator: every data flow of docs/flywheel-design.md §2, connected.

    platform.flywheel.status()        every flow F1..F13: counts, last run, next due
    platform.flywheel.tick()          run the due stages now (and drain the queue)
    python -m cellgen_platform.flywheel night [--only a,c] [--dry-run]
    python -m cellgen_platform.flywheel status | tick [--stages a,b] | run-stage NAME

How it turns: ``ActionService.on_finish`` runs ``Knowledge.ingest`` first (F2,
synchronous), then this module's hook, which only counts and enqueues. One
background thread runs the queued stages one at a time, so the API is never
blocked and no two stages run together:

  =========  =====================================  ===============================
  stage      trigger (closed episodes, settings)     action
  =========  =====================================  ===============================
  precision  every FLYWHEEL_PRECISION_EVERY, tick    precision.probe_due (F3)
  predictor  every FLYWHEEL_PREDICTOR_EVERY          predictor.maybe_retrain (F5)
  reflect    FLYWHEEL_REFLECT=1 and an LLM is up     knowledge.reflect_pending (F2)
  check      every FLYWHEEL_CHECK_EVERY, tick        cellgen_platform.check (F13)
  weights    tick                                    registry status only (F7)
  =========  =====================================  ===============================

Every call into another package is feature-detected: a missing interface is
reported as "not available yet", never raised. The background thread runs
only when FLYWHEEL_AUTO says so (default: on for the main store only), so
tests and experiment copies of the database never turn the wheel by
themselves; ``tick()`` always works.

The night queue (§10) runs the long jobs that must never run in the day, one
after another, each in its own process with a time budget, logging to
``data/night/<YYYYMMDD>/`` and finishing with ``summary.md``.
"""

from __future__ import annotations

import argparse
import collections
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from cellgen_platform import promotions
from cellgen_platform.config import REPO_ROOT, Settings, _env
from cellgen_platform.db import Database, dumps, loads, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS flywheel_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    stage        TEXT NOT NULL,
    started_at   REAL NOT NULL,
    finished_at  REAL,
    status       TEXT NOT NULL DEFAULT 'running',   -- running | ok | skipped | unavailable | violation | error
    detail       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS flywheel_runs_stage ON flywheel_runs(stage, id);
"""

STAGES = ("precision", "predictor", "reflect", "check", "weights")

FLOWS = [
    ("F1", "操作"),
    ("F2", "顯式學習（ingest）"),
    ("F3", "精確度門檻"),
    ("F4", "簡報與歸因"),
    ("F5", "預測器訓練"),
    ("F6", "預測器使用"),
    ("F7", "權重層微調"),
    ("F8", "評估與晉升"),
    ("F9", "實驗區橋接"),
    ("F10", "開發區待辦"),
    ("F11", "資料生成"),
    ("F12", "資料分級"),
    ("F13", "一致性檢查"),
]

PLATFORM_DIR = REPO_ROOT / "services" / "platform"


def _unavailable(what: str) -> dict:
    return {"status": "unavailable", "message": f"{what}還沒裝好"}


def _small(value, limit: int = 4000):
    """Keep run details small: long lists become their length."""
    if isinstance(value, list):
        return value if len(dumps(value)) <= limit else {"items": len(value)}
    if isinstance(value, dict):
        text = dumps(value)
        if len(text) <= limit:
            return value
        return {k: _small(v, limit // max(1, len(value))) for k, v in list(value.items())[:40]}
    return value


def _tables(db: Database) -> set[str]:
    return {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(db: Database, table: str) -> set[str]:
    return {r["name"] for r in db.query(f"PRAGMA table_info({table})")}


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


# ===================================================================== wheel
class Flywheel:
    def __init__(self, platform, *, auto: bool | None = None, stages: dict | None = None):
        self.p = platform
        self.db: Database = platform.db
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                self.db.execute(stmt)
        promotions.ensure(self.db)
        # A row still "running" is almost always from a process that died, and the page would
        # show it for ever. If its process is alive after all, it writes the real end over this.
        self.db.execute("UPDATE flywheel_runs SET status='interrupted' WHERE status='running'")
        s = platform.settings
        self.auto = self._auto_default(s) if auto is None else bool(auto)
        self.stages = {"precision": self._stage_precision, "predictor": self._stage_predictor,
                       "reflect": self._stage_reflect, "check": self._stage_check,
                       "weights": self._stage_weights}
        if stages:
            self.stages.update(stages)
        self.counters = collections.Counter()
        self.last_check: dict | None = None
        self._queue: collections.deque[str] = collections.deque()
        self._cv = threading.Condition()
        self._run_lock = threading.Lock()
        self._paused = False
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self._current: str | None = None
        platform.service.on_finish.append(self._on_finish)

    @staticmethod
    def _auto_default(s) -> bool:
        flag = (getattr(s, "flywheel_auto", "") or "").strip()
        if flag in ("0", "1"):
            return flag == "1"
        main = Path(_env("PLATFORM_DATA", str(REPO_ROOT / "data" / "platform"))).resolve()
        return Path(s.data_dir).resolve() == main

    # ----------------------------------------------------------- triggers
    def _on_finish(self, episode_id: str) -> None:
        """Count and enqueue. Cheap, and never raises into the service."""
        try:
            row = self.db.one("SELECT tags FROM episodes WHERE id=?", (episode_id,))
            if row and "probe" in (loads(row["tags"], []) or []):
                return  # the wheel's own replays must not trigger more replays
            self.counters["closed"] += 1
            n = self.counters["closed"]
            s = self.p.settings
            for stage, every in (("predictor", getattr(s, "flywheel_predictor_every", 1)),
                                 ("precision", getattr(s, "flywheel_precision_every", 10)),
                                 ("check", getattr(s, "flywheel_check_every", 25))):
                if every and every > 0 and n % every == 0:
                    self.enqueue(stage)
            if getattr(s, "flywheel_reflect", False):
                self.enqueue("reflect")
        except Exception:
            logger.exception(f"flywheel hook failed for {episode_id}")

    def enqueue(self, stage: str) -> bool:
        if stage not in self.stages:
            raise ValueError(f"unknown stage {stage}; known: {', '.join(self.stages)}")
        with self._cv:
            if stage in self._queue:
                return False
            self._queue.append(stage)
            self._cv.notify_all()
        self._ensure_worker()
        return True

    # ------------------------------------------------------------- worker
    def _ensure_worker(self) -> None:
        if not self.auto or self._stopped.is_set():
            return
        with self._cv:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, daemon=True, name="flywheel")
                self._thread.start()

    def _loop(self) -> None:
        while not self._stopped.is_set():
            with self._cv:
                while not self._stopped.is_set() and (self._paused or not self._queue):
                    self._cv.wait(timeout=1.0)
                if self._stopped.is_set():
                    return
                stage = self._queue.popleft()
            # Replays use the solver: let a person's or an agent's solve finish first.
            while stage == "precision" and self.p.service.progress and not self._stopped.is_set():
                self._stopped.wait(1.0)
            if self._stopped.is_set():
                return
            try:
                self.run_stage(stage, trigger="auto")
            except Exception:  # run_stage already records errors; this is a last guard
                logger.exception(f"flywheel stage {stage} crashed")

    def pause(self) -> dict:
        with self._cv:
            self._paused = True
        return {"paused": True}

    def resume(self) -> dict:
        with self._cv:
            self._paused = False
            self._cv.notify_all()
        self._ensure_worker()
        return {"paused": False}

    def stop(self, timeout: float = 30.0) -> None:
        """Stop the worker and wait for it (test teardown, shutdown)."""
        self._stopped.set()
        with self._cv:
            self._cv.notify_all()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # -------------------------------------------------------------- stages
    def run_stage(self, stage: str, trigger: str = "manual", **kw) -> dict:
        fn = self.stages.get(stage)
        if fn is None:
            raise ValueError(f"unknown stage {stage}; known: {', '.join(self.stages)}")
        with self._run_lock:
            self._current = stage
            rid = self.db.execute("INSERT INTO flywheel_runs (stage, started_at, status, detail) VALUES (?,?,?,?)",
                                  (stage, now(), "running", dumps({"trigger": trigger}))).lastrowid
            try:
                out = fn(**kw) if kw else fn()
                out = dict(out) if isinstance(out, dict) else {"result": out}
                status = str(out.pop("status", "ok"))
            except Exception as exc:
                logger.exception(f"flywheel stage {stage} failed")
                status, out = "error", {"error": f"{type(exc).__name__}: {exc}"}
            finally:
                self._current = None
            detail = {"trigger": trigger, **_small(out)}
            self.db.execute("UPDATE flywheel_runs SET finished_at=?, status=?, detail=? WHERE id=?",
                            (now(), status, dumps(detail), rid))
        return {"stage": stage, "status": status, **out}

    def tick(self, stages: list[str] | None = None) -> dict:
        """Run the named (or due) stages now, then everything queued; return when done.

        Works while paused too: a tick is a person asking for it."""
        names = list(stages) if stages else self._due_on_tick()
        for n in names:
            if n not in self.stages:
                raise ValueError(f"unknown stage {n}; known: {', '.join(self.stages)}")
        with self._cv:
            queued = list(self._queue)
            self._queue.clear()
        ran = {}
        for n in dict.fromkeys([*names, *queued]):
            ran[n] = self.run_stage(n, trigger="tick")
        # A stage the worker had already taken holds the run lock: wait for it.
        with self._run_lock:
            pass
        return {"ran": {k: {"status": v["status"], **{x: y for x, y in v.items() if x not in ("stage", "status")}}
                        for k, v in ran.items()}}

    def _due_on_tick(self) -> list[str]:
        names = ["precision", "predictor", "check", "weights"]
        if getattr(self.p.settings, "flywheel_reflect", False):
            names.insert(2, "reflect")
        return names

    def _stage_precision(self, limit: int | None = None, max_states: int | None = None) -> dict:
        """Recount the bounds, then replay due entries. By day a few replays (settings); a caller
        that names a limit (the night queue) gets the full depth."""
        prec = _try_import("cellgen_platform.precision")
        if prec is None or not hasattr(prec, "probe_due"):
            return _unavailable("精確度模組")
        out = {}
        recompute = getattr(self.p.knowledge, "recompute_precision", None)
        if callable(recompute):
            out["recompute"] = _small(recompute())
        lim = limit if limit is not None else getattr(self.p.settings, "flywheel_precision_limit", 1)
        states = max_states or (6 if limit is not None else getattr(self.p.settings, "flywheel_probe_states", 3))
        out["probes"] = _small(prec.probe_due(self.p, limit=lim, max_states=states))
        return out

    def _stage_predictor(self, min_new: int | None = None) -> dict:
        retrain = getattr(self.p.predictor, "maybe_retrain", None)
        if not callable(retrain):
            return _unavailable("預測器自動重訓")
        res = retrain(min_new=min_new)
        if res is None:
            return {"status": "skipped", "message": "新樣本還不夠，先不重訓"}
        return {"result": _small(res)}

    def _stage_reflect(self, limit: int | None = None) -> dict:
        s = self.p.settings
        if not getattr(s, "flywheel_reflect", False):
            return {"status": "skipped", "message": "反思預設關閉（設 CELLGEN_FLYWHEEL_REFLECT=1 才開）"}
        fn = getattr(self.p.knowledge, "reflect_pending", None)
        if not callable(fn):
            return _unavailable("補做反思")
        client = self.p.reflect_client()
        ping = client.ping() if hasattr(client, "ping") else {"reachable": True}
        if not ping.get("reachable"):
            return {"status": "skipped", "message": "LLM 連不上，這次不反思"}
        lim = limit if limit is not None else getattr(s, "flywheel_reflect_limit", 5)
        return {"result": _small(fn(client.complete, lim))}

    def _stage_check(self) -> dict:
        from cellgen_platform import check
        report = check.run(self.db, self.p.settings.data_dir, settings=self.p.settings)
        self.last_check = report
        failed = [{"id": i["id"], "name": i["name"], "count": i["count"]} for i in report["invariants"] if not i["ok"]]
        return {"status": "ok" if report["ok"] else "violation", "ok": report["ok"], "failed": failed}

    def _stage_weights(self) -> dict:
        info = weights_info(self.p)
        if not info.get("available"):
            return _unavailable("權重模組")
        return {"active": info.get("active"), "versions": info.get("versions")}

    # -------------------------------------------------------------- status
    def _last(self, stage: str) -> dict | None:
        r = self.db.one("SELECT * FROM flywheel_runs WHERE stage=? ORDER BY id DESC LIMIT 1", (stage,))
        if r is None:
            return None
        r["detail"] = loads(r["detail"], {})
        return r

    def _next_due(self, every_attr: str, default: int) -> str:
        every = getattr(self.p.settings, every_attr, default) or 0
        if every <= 0:
            return "只在手動執行時"
        left = every - (self.counters["closed"] % every)
        return f"再 {left} 集結束後"

    def status(self) -> dict:
        flows = []
        for fid, name in FLOWS:
            try:
                info = getattr(self, f"_flow_{fid.lower()}")()
            except Exception as exc:
                info = {"available": False, "counts": {}, "last_result": f"讀取失敗：{exc}"}
            flows.append({"id": fid, "name": name, "counts": info.get("counts", {}),
                          "last_run": info.get("last_run"), "last_result": info.get("last_result"),
                          "next_due": info.get("next_due"), "available": bool(info.get("available", True))})
        with self._cv:
            queue = list(self._queue)
        return {"flows": flows, "promotions": promotions.recent(self.db, limit=20), "queue": queue,
                "paused": self._paused, "running": self.running, "auto": self.auto, "current": self._current,
                "closed_since_start": self.counters["closed"],
                "stages": {s: self._run_view(self._last(s)) for s in self.stages}}

    @staticmethod
    def _run_view(r: dict | None) -> dict | None:
        if r is None:
            return None
        return {"status": r["status"], "started_at": r["started_at"], "finished_at": r["finished_at"],
                "detail": r["detail"]}

    def _stage_flow(self, stage: str) -> dict:
        r = self._last(stage)
        if r is None:
            return {"last_run": None, "last_result": None}
        d = {k: v for k, v in r["detail"].items() if k != "trigger"}
        return {"last_run": r["finished_at"] or r["started_at"],
                "last_result": {"status": r["status"], **_small(d, 1500)}}

    def _count(self, sql: str, args=()) -> int:
        row = self.db.one(sql, args)
        return int(next(iter(row.values()))) if row else 0

    def _flow_f1(self) -> dict:
        rows = self.db.query("SELECT status, COUNT(*) n FROM episodes GROUP BY status")
        last = self.db.one("SELECT MAX(ts) t FROM events")
        by = {r["status"]: r["n"] for r in rows}
        return {"counts": {"episodes": sum(by.values()), "open": by.get("open", 0), "by_status": by,
                           "events": self._count("SELECT COUNT(*) FROM events")},
                "last_run": last["t"] if last else None, "last_result": None, "next_due": "隨時（任何操作者）"}

    def _flow_f2(self) -> dict:
        by = {r["status"]: r["n"] for r in self.db.query("SELECT status, COUNT(*) n FROM playbook GROUP BY status")}
        last = self.db.one("SELECT MAX(ts) t FROM playbook_log WHERE op IN ('COUNT','ADD')")
        refl = self._last("reflect")
        return {"counts": {"entries": by, "counts_logged": self._count("SELECT COUNT(*) FROM playbook_log WHERE op='COUNT'"),
                           "cases": self._count("SELECT COUNT(*) FROM cases")},
                "last_run": last["t"] if last else None,
                "last_result": {"reflect": refl["status"]} if refl else None, "next_due": "每集結束時（同步）"}

    def _flow_f3(self) -> dict:
        avail = _try_import("cellgen_platform.precision") is not None
        counts = {}
        cols = _columns(self.db, "playbook")
        if "precision_lb" in cols:
            counts["with_precision"] = self._count("SELECT COUNT(*) FROM playbook WHERE precision_lb IS NOT NULL")
        if "precision_probes" in _tables(self.db):
            counts["probes"] = self._count("SELECT COUNT(*) FROM precision_probes")
        counts["promotions"] = self._count("SELECT COUNT(*) FROM promotions WHERE kind='knowledge'")
        return {**self._stage_flow("precision"), "counts": counts, "available": avail,
                "next_due": self._next_due("flywheel_precision_every", 10) + "，或按「立即執行」"}

    def _flow_f4(self) -> dict:
        if "brief_log" not in _tables(self.db):
            return {"available": False, "counts": {}, "last_result": "歸因表還沒建立"}
        return {"counts": {"shown": self._count("SELECT COUNT(*) FROM brief_log"),
                           "cited": self._count("SELECT COUNT(*) FROM brief_log WHERE cited=1")},
                "next_due": "agent 每一輪"}

    def _flow_f5(self) -> dict:
        info = self.p.predictor.info()
        counts = {"versions": len(info.get("versions") or []), "active_version": info.get("active_version")}
        rs = getattr(self.p.predictor, "retrain_status", None)
        if callable(rs):
            try:
                counts["retrain"] = _small(rs(), 800)
            except Exception:
                pass
        return {**self._stage_flow("predictor"), "counts": counts,
                "available": callable(getattr(self.p.predictor, "maybe_retrain", None)),
                "next_due": self._next_due("flywheel_predictor_every", 1)}

    def _flow_f6(self) -> dict:
        avail = callable(getattr(self.p.predictor, "calibration", None))
        counts = {}
        if "prediction_log" in _tables(self.db):
            counts["predictions_logged"] = self._count("SELECT COUNT(*) FROM prediction_log")
        return {"counts": counts, "available": avail, "next_due": "agent 每一輪"}

    def _flow_f7(self) -> dict:
        info = weights_info(self.p)
        return {**self._stage_flow("weights"), "available": info.get("available", False),
                "counts": {"versions": info.get("versions"), "active": info.get("active")},
                "next_due": "夜間佇列（階段 b）"}

    def _flow_f8(self) -> dict:
        by = {r["kind"]: r["n"] for r in self.db.query("SELECT kind, COUNT(*) n FROM promotions GROUP BY kind")}
        last = self.db.one("SELECT MAX(created_at) t FROM eval_runs")
        return {"counts": {"eval_runs": self._count("SELECT COUNT(*) FROM eval_runs"), "promotions": by},
                "last_run": last["t"] if last else None, "next_due": "有候選版本時"}

    def _flow_f9(self) -> dict:
        avail = _try_import("cellgen_platform.bridge") is not None
        counts = {}
        if "bridge_runs" in _tables(self.db):
            counts["imported_runs"] = self._count("SELECT COUNT(*) FROM bridge_runs")
            last = self.db.one("SELECT MAX(imported_at) t FROM bridge_runs")
            return {"counts": counts, "available": avail, "last_run": last["t"] if last else None,
                    "next_due": "實驗 run 完成時"}
        return {"counts": counts, "available": avail, "next_due": "實驗 run 完成時"}

    def _flow_f10(self) -> dict:
        bridge = _try_import("cellgen_platform.bridge")
        fn = getattr(bridge, "devzone_backlog", None) if bridge else None
        if not callable(fn):
            return {"available": False, "counts": {}, "last_result": "開發區待辦還沒裝好"}
        items = fn(self.p)
        items = items.get("items", items) if isinstance(items, dict) else items
        kinds = collections.Counter((i.get("kind") if isinstance(i, dict) else "?") for i in items or [])
        return {"counts": {"items": len(items or []), "by_kind": dict(kinds)}, "next_due": "知識缺口出現時"}

    def _flow_f11(self) -> dict:
        counts = {"explore_episodes": self._count("SELECT COUNT(*) FROM episodes WHERE operator='auto_explore'"),
                  "library_episodes": self._count("SELECT COUNT(*) FROM episodes WHERE tags LIKE '%\"library\"%'"),
                  "jobs_running": sum(1 for j in getattr(self.p.jobs, "jobs", {}).values() if j.status == "running")}
        return {"counts": counts, "next_due": "手動，或夜間佇列（階段 e）"}

    def _flow_f12(self) -> dict:
        counts = {"confidential_episodes": self._count("SELECT COUNT(*) FROM episodes WHERE confidential=1")}
        if "data_class" in _columns(self.db, "playbook"):
            counts["confidential_entries"] = self._count("SELECT COUNT(*) FROM playbook WHERE data_class='confidential'")
        res = None
        if self.last_check:
            inv7 = next((i for i in self.last_check["invariants"] if i["id"] == 7), None)
            res = {"ok": inv7["ok"], "count": inv7["count"]} if inv7 else None
        return {"counts": counts, "last_result": res, "next_due": "每個出口都檢查"}

    def _flow_f13(self) -> dict:
        return {**self._stage_flow("check"), "counts": {"runs": self._count(
            "SELECT COUNT(*) FROM flywheel_runs WHERE stage='check'")},
                "next_due": self._next_due("flywheel_check_every", 25) + "，或按「立即執行」"}


# ================================================================ readiness
def weights_info(platform) -> dict:
    W = _try_import("cellgen_platform.weights")
    reg_fn = getattr(W, "registry", None) if W else None
    out = {"available": callable(reg_fn), "train_env": train_env(platform.settings)}
    if not callable(reg_fn):
        return out
    try:
        reg = reg_fn(platform)
        versions = reg.list() if hasattr(reg, "list") else []
        active = reg.active_model() if hasattr(reg, "active_model") else None
        out.update(versions=len(versions or []), active=active)
    except Exception as exc:
        out.update(error=f"{type(exc).__name__}: {exc}")
    return out


def train_env(settings) -> str | None:
    """The GPU training environment's python, if one exists."""
    cands = []
    for attr in ("weights_train_python", "weights_train_env", "train_env", "weights_venv"):
        v = getattr(settings, attr, None)
        if v:
            cands.append(Path(v))
    if os.environ.get("CELLGEN_WEIGHTS_TRAIN_PYTHON"):
        cands.append(Path(os.environ["CELLGEN_WEIGHTS_TRAIN_PYTHON"]))
    cands += [REPO_ROOT / ".venv-train", Path("D:/kns-core/.venv-train")]
    for c in cands:
        for exe in (c, c / "Scripts" / "python.exe", c / "bin" / "python"):
            if exe.is_file():
                return str(exe)
    return None


def _http_get_json(url: str, timeout: float = 2.0):
    import httpx
    r = httpx.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _comp(ok: bool, message: str, fix: str = "", required: bool = False, **extra) -> dict:
    return {"ok": bool(ok), "message": message, "fix": "" if ok else fix, "required": required, **extra}


def readiness(platform, experiments=None) -> dict:
    """GET /health/ready: is every component up? Plain Chinese, with a fix for each problem."""
    comps: dict[str, dict] = {}

    def guard(name, fn):
        try:
            comps[name] = fn()
        except Exception as exc:
            comps[name] = _comp(False, f"{name} 檢查失敗：{exc}", "看 API 的 log")

    s = platform.settings

    def db():
        n = platform.db.one("SELECT COUNT(*) n FROM episodes")["n"]
        return _comp(True, f"資料庫正常，{n} 集紀錄", required=True, path=str(s.db_path))
    guard("db", db)

    def engine():
        presets = platform.presets()
        ok = s.engine_src.is_dir() and bool(presets)
        return _comp(ok, f"引擎在，{len(presets)} 種製程" if ok else "找不到引擎",
                     "確認 engine/ 資料夾存在，或設定 CELLGEN_ENGINE_SRC", required=True,
                     version=platform.engine_version)
    guard("engine", engine)

    def solver():
        ok = importlib.util.find_spec("ortools") is not None
        return _comp(ok, "求解器（OR-Tools）已安裝" if ok else "沒有裝 OR-Tools",
                     "執行 scripts/start.ps1 -Install", required=True)
    guard("solver", solver)

    def ollama():
        root = s.llm_base_url.rstrip("/")
        root = root[:-3] if root.endswith("/v1") else root
        try:
            tags = _http_get_json(f"{root}/api/tags", timeout=2.0)
        except Exception:
            return _comp(False, "Ollama 沒開", "執行 ollama serve", url=root)
        names = [m.get("name") or m.get("model") for m in (tags or {}).get("models", [])]
        want = s.llm_model
        pulled = want in names or f"{want}:latest" in names
        return _comp(pulled, f"Ollama 開著，模型 {want} 已下載" if pulled else f"Ollama 開著，但沒有模型 {want}",
                     f"執行 ollama pull {want}", url=root, models=names)
    guard("ollama", ollama)

    def predictor():
        info = platform.predictor.info()
        v = info.get("active_version")
        return _comp(v is not None, f"預測器版本 {v}" if v is not None else "預測器還沒訓練",
                     "跑幾集之後按「訓練」，或等飛輪自動訓練", active_version=v)
    guard("predictor", predictor)

    def knowledge():
        by = {r["status"]: r["n"] for r in platform.db.query("SELECT status, COUNT(*) n FROM playbook GROUP BY status")}
        pages = len(list(s.wiki_dir.rglob("*.md"))) if s.wiki_dir.is_dir() else 0
        return _comp(True, f"知識庫 {sum(by.values())} 條、{pages} 頁", entries=by, pages=pages)
    guard("knowledge", knowledge)

    def verifier():
        from cellgen_platform import verifier as V
        fams = sorted(getattr(V, "LVS_FAMILIES", []))
        drc = bool(getattr(s, "drc_deck", ""))
        return _comp(bool(fams), f"驗證器：求解、結構、邏輯 LVS（{'、'.join(fams)}）" + ("、DRC" if drc else "；DRC 未設定"),
                     "更新 cellgen_platform", lvs_families=fams, drc=drc)
    guard("verifier", verifier)

    def weights():
        info = weights_info(platform)
        if not info.get("available"):
            return _comp(False, "權重模組還沒裝好", "等權重層更新", train_env=info.get("train_env"))
        env = info.get("train_env")
        active = info.get("active")
        msg = f"微調模型：{active or '用原始模型'}；訓練環境{'在' if env else '不在'}"
        return _comp(True, msg, "" if env else "執行 scripts/setup-train-env.ps1", **info)
    guard("weights", weights)

    def experiments_comp():
        kind = None
        if experiments is not None:
            for attr in ("executor_info", "executor_kind", "executor"):
                v = getattr(experiments, attr, None)
                if v is None:
                    continue
                v = v() if callable(v) and attr == "executor_info" else v
                if isinstance(v, dict):
                    kind = v.get("kind") or v.get("name")
                elif isinstance(v, str):
                    kind = v
                else:
                    kind = getattr(v, "kind", None) or getattr(v, "name", None) or type(v).__name__
                break
        if kind is None:
            bridge = _try_import("cellgen_platform.bridge")
            fn = getattr(bridge, "executor_info", None) if bridge else None
            if callable(fn):
                v = fn()
                kind = v.get("kind") if isinstance(v, dict) else v
        if experiments is None and kind is None:
            return _comp(False, "實驗區沒有啟動（只開了平台）", "用 scripts/start.ps1 啟動完整 API")
        return _comp(True, f"實驗區在，執行器：{kind or '本機'}", executor=kind)
    guard("experiments", experiments_comp)

    def flywheel():
        w = getattr(platform, "flywheel", None)
        if w is None:
            return _comp(False, "飛輪沒有接上", "更新 cellgen_platform")
        if w._paused:
            return _comp(False, "飛輪暫停中", "到「系統狀態」按「繼續」", running=w.running, auto=w.auto)
        msg = "飛輪在轉" if w.running else ("飛輪待命（有工作才轉）" if w.auto else "飛輪只在手動執行時轉")
        return _comp(True, msg, running=w.running, auto=w.auto, queue=list(w._queue))
    guard("flywheel", flywheel)

    ready = all(c["ok"] for c in comps.values() if c.get("required"))
    return {"ready": ready, "components": comps,
            "summary": "可以用了" if ready else "還不能用：" + "、".join(
                c["message"] for c in comps.values() if c.get("required") and not c["ok"])}


# ================================================================ night queue
@dataclass
class NightStage:
    key: str
    title: str
    budget: int                                   # seconds for the whole stage
    steps: list[dict] = field(default_factory=list)   # {"label", "cmd": [...], "cwd", "env"} or {"label", "call"}
    skip: str | None = None


DEFAULT_BUDGETS = {"a": 9 * 3600, "b": 2 * 3600, "c": 3600, "d": 1800, "e": 2 * 3600, "f": 900}
EXP1_DIR = REPO_ROOT / "data" / "experiments" / "exp1"
LIBRARY_PRESET = "FinFET_2M0_SH"


def _py() -> str:
    venv = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
    return str(venv) if venv.is_file() else sys.executable


def _exp1_recent(minutes: float = 15) -> float | None:
    """Minutes since exp1's runs.jsonl last changed, if that is recent (a run is probably live)."""
    files = [f for f in (EXP1_DIR / "runs.jsonl", EXP1_DIR / "run.log") if f.is_file()]
    if not files:
        return None
    age = (time.time() - max(f.stat().st_mtime for f in files)) / 60
    return age if age < minutes else None


def _backup_exp1(night_dir: Path) -> dict:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = EXP1_DIR / f"runs-backup-{stamp}"
    moved = []
    for name in ("runs.jsonl", "runs-scored.json"):
        src = EXP1_DIR / name
        if src.is_file():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / name)
            src.unlink()      # the run is resumable: a kept runs.jsonl would make it skip everything
            moved.append(name)
    return {"backup": str(dest) if moved else None, "moved": moved}


def _library_pass(preset: str = LIBRARY_PRESET) -> tuple[int, int]:
    """(pass to run, open stuck cells): the next pass over the stuck cells, or pass 1 if never run."""
    d = REPO_ROOT / "data" / "library" / preset
    runs = d / "runs.jsonl"
    passes = []
    if runs.is_file():
        for line in runs.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    passes.append(int(json.loads(line).get("pass_no", 1)))
                except Exception:
                    pass
    stuck = []
    if (d / "stuck.json").is_file():
        try:
            stuck = [s for s in json.loads((d / "stuck.json").read_text(encoding="utf-8")) if not s.get("resolved")]
        except Exception:
            stuck = []
    if not passes:
        return 1, 0
    return max(passes) + 1, len(stuck)


def _weights_steps() -> tuple[list[dict], str | None]:
    """The weight tier's CLI, if the package exists. Prefer its own night pipeline."""
    spec = importlib.util.find_spec("cellgen_platform.weights")
    if spec is None:
        return [], "權重模組（cellgen_platform.weights）還沒裝好，跳過"
    try:
        out = subprocess.run([_py(), "-m", "cellgen_platform.weights", "--help"], cwd=str(PLATFORM_DIR),
                             capture_output=True, text=True, timeout=60, env=_night_env(),
                             encoding="utf-8", errors="replace")
        helptext = (out.stdout or "") + (out.stderr or "")
    except Exception as exc:
        return [], f"讀不到權重 CLI：{exc}"
    if out.returncode != 0:
        return [], "權重 CLI 還不能執行（python -m cellgen_platform.weights --help 失敗），跳過"
    import re
    subs = set()
    for group in re.findall(r"\{([A-Za-z0-9_,\-]+)\}", helptext):   # argparse lists subcommands as {a,b,c}
        subs |= set(group.split(","))
    base = [_py(), "-m", "cellgen_platform.weights"]
    for pipeline in ("night", "pipeline", "all"):
        if pipeline in subs:
            return [{"label": f"weights {pipeline}", "cmd": base + [pipeline]}], None
    steps = [{"label": f"weights {sub}", "cmd": base + [sub]} for sub in ("export", "train", "eval", "gate")
             if sub in subs]
    if not steps:
        return [], "權重 CLI 沒有 export/train/eval 子命令，跳過"
    return steps, None


def _night_env() -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["CELLGEN_FLYWHEEL_AUTO"] = "0"   # each stage does its own work; no background wheel inside it
    return env


def night_plan(only: list[str] | set[str] | None = None, budgets: dict | None = None, *, force: bool = False,
               settings: Settings | None = None) -> list[NightStage]:
    b = {**DEFAULT_BUDGETS, **(budgets or {})}
    py = _py()
    stages: list[NightStage] = []

    a = NightStage("a", "實驗 1 用最終程式碼重跑＋報告", b["a"], [
        {"label": "backup runs.jsonl / runs-scored.json", "call": "backup_exp1"},
        {"label": "exp1 run --seeds 1", "cmd": [py, "-m", "experiments.exp1_gate", "run", "--seeds", "1"]},
        {"label": "exp1 report", "cmd": [py, "-m", "experiments.exp1_gate", "report"]},
    ])
    if not (EXP1_DIR / "tasks.json").is_file():
        a.skip = "沒有 data/experiments/exp1/tasks.json（先跑 snapshot/screen/build）"
    elif not force and (age := _exp1_recent()) is not None:
        a.skip = f"實驗 1 的紀錄 {age:.0f} 分鐘前還在更新，可能還在跑；加 --force 才重跑"
    stages.append(a)

    wsteps, wskip = _weights_steps()
    stages.append(NightStage("b", "權重層完整微調＋評估（過門檻才啟用）", b["b"], wsteps, wskip))

    stages.append(NightStage("c", "所有到期條目的精確度探針", b["c"], [
        {"label": "precision probes (all due)",
         "cmd": [py, "-m", "cellgen_platform.flywheel", "run-stage", "precision", "--limit", "100000",
                 "--max-states", "20"]}]))
    stages.append(NightStage("d", "預測器重訓＋門檻", b["d"], [
        {"label": "predictor retrain gate", "cmd": [py, "-m", "cellgen_platform.flywheel", "run-stage", "predictor"]}]))

    pass_no, open_stuck = _library_pass()
    e = NightStage("e", f"library_run 補卡住的 cell（{LIBRARY_PRESET}，第 {pass_no} 輪）", b["e"], [
        {"label": f"library_run pass {pass_no}",
         "cmd": [py, "-m", "experiments.library_run", "run", "--preset", LIBRARY_PRESET, "--pass", str(pass_no)]}])
    if pass_no > 1 and open_stuck == 0:
        e.skip = "沒有還卡住的 cell"
    stages.append(e)

    stages.append(NightStage("f", "一致性檢查", b["f"], [
        {"label": "conformance check", "cmd": [py, "-m", "cellgen_platform.check"]}]))
    if only:
        # The order given is the order run: `--only c,d,b` does the short learning stages first.
        order = sorted(only) if isinstance(only, (set, frozenset)) else list(only)      # a set has no order
        stages = sorted((s for s in stages if s.key in order), key=lambda s: order.index(s.key))
    return stages


def _kill_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except Exception:
            proc.kill()
    try:
        proc.wait(timeout=30)
    except Exception:
        pass


def _run_step(step: dict, log_path: Path, deadline: float, night_dir: Path) -> dict:
    t0 = time.time()
    if "call" in step:
        out = {"backup_exp1": _backup_exp1}[step["call"]](night_dir)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"\n=== {step['label']}\n{json.dumps(out, ensure_ascii=False)}\n")
        return {"label": step["label"], "status": "ok", "sec": round(time.time() - t0), "detail": out}
    left = deadline - time.time()
    if left <= 0:
        return {"label": step["label"], "status": "timeout", "sec": 0, "detail": "這個階段的時間用完了"}
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"\n=== {step['label']}\n$ {' '.join(step['cmd'])}\n")
        f.flush()
        kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else \
            {"start_new_session": True}
        proc = subprocess.Popen(step["cmd"], cwd=str(step.get("cwd") or PLATFORM_DIR), env=_night_env(),
                                stdout=f, stderr=subprocess.STDOUT, **kw)
        try:
            rc = proc.wait(timeout=left)
            status = "ok" if rc == 0 else f"exit {rc}"
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            status = "timeout"
    return {"label": step["label"], "status": status, "sec": round(time.time() - t0)}


def run_night(only: list[str] | set[str] | None = None, dry_run: bool = False, budgets: dict | None = None,
              force: bool = False, night_dir: Path | None = None) -> dict:
    s = Settings()
    plan = night_plan(only, budgets, force=force, settings=s)
    day = time.strftime("%Y%m%d")
    out_dir = Path(night_dir or s.night_dir) / day
    lines = []
    for st in plan:
        lines.append(f"[{st.key}] {st.title}  (budget {st.budget // 60} min)")
        if st.skip:
            lines.append(f"    SKIP: {st.skip}")
            continue
        for step in st.steps:
            lines.append(f"    - {step['label']}: " + (" ".join(step["cmd"]) if "cmd" in step else f"<{step['call']}>"))
    if dry_run:
        return {"dry_run": True, "out_dir": str(out_dir), "plan": lines,
                "stages": [{"key": st.key, "title": st.title, "budget": st.budget, "skip": st.skip,
                            "steps": [{"label": x["label"], "cmd": x.get("cmd"), "call": x.get("call")}
                                      for x in st.steps]} for st in plan]}
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    t_all = time.time()
    for st in plan:
        rec = {"key": st.key, "title": st.title, "budget": st.budget, "started": time.strftime("%H:%M:%S")}
        if st.skip:
            rec.update(status="skipped", reason=st.skip, steps=[])
            results.append(rec)
            continue
        log_path = out_dir / f"{st.key}.log"
        deadline = time.time() + st.budget
        steps = []
        for step in st.steps:
            try:
                r = _run_step(step, log_path, deadline, out_dir)
            except Exception as exc:     # the queue goes on after a failure
                r = {"label": step["label"], "status": f"error {type(exc).__name__}: {exc}", "sec": 0}
            steps.append(r)
            if r["status"] != "ok":
                break
        rec.update(steps=steps, status="ok" if all(x["status"] == "ok" for x in steps) else steps[-1]["status"],
                   log=str(log_path), finished=time.strftime("%H:%M:%S"))
        results.append(rec)
        (out_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = _night_summary(day, results, time.time() - t_all)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    (out_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"dry_run": False, "out_dir": str(out_dir), "results": results}


def _night_summary(day: str, results: list[dict], seconds: float) -> str:
    lines = [f"# 夜間佇列 {day}", "", f"總共 {seconds / 3600:.1f} 小時。", "",
             "| 階段 | 內容 | 結果 | 時間 | 紀錄 |", "|---|---|---|---|---|"]
    for r in results:
        sec = sum(x.get("sec", 0) for x in r.get("steps", []))
        why = r.get("reason") or ""
        lines.append(f"| {r['key']} | {r['title']} | {r['status']}{('：' + why) if why else ''} | "
                     f"{sec // 60} 分 | {Path(r['log']).name if r.get('log') else '-'} |")
    lines += ["", "失敗或逾時的階段不會擋住後面的階段。詳細輸出在同一個資料夾的 <階段>.log。", ""]
    return "\n".join(lines)


# ======================================================================= CLI
def _platform():
    from cellgen_platform.platform import Platform
    return Platform(Settings())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cellgen_platform.flywheel")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("night", help="run the night queue (stages a-f)")
    n.add_argument("--only", default="", help="comma-separated stages, run in this order, e.g. c,d,b,a")
    n.add_argument("--dry-run", action="store_true")
    n.add_argument("--force", action="store_true", help="rerun exp1 even if it looks live")
    n.add_argument("--budget", action="append", default=[], help="stage=minutes, e.g. a=480")
    t = sub.add_parser("tick")
    t.add_argument("--stages", default="")
    sub.add_parser("status")
    r = sub.add_parser("run-stage")
    r.add_argument("stage", choices=STAGES)
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--max-states", type=int, default=None, help="replays per entry (precision)")
    args = ap.parse_args(argv)

    if args.cmd == "night":
        budgets = {}
        for b in args.budget:
            k, _, v = b.partition("=")
            budgets[k.strip()] = int(float(v) * 60)
        only = [x.strip() for x in args.only.split(",") if x.strip()] or None
        out = run_night(only, args.dry_run, budgets, args.force)
        if args.dry_run:
            print(f"(dry run) 會寫到 {out['out_dir']}")
            print("\n".join(out["plan"]))
        else:
            print((Path(out["out_dir"]) / "summary.md").read_text(encoding="utf-8"))
        return 0

    p = _platform()
    try:
        if args.cmd == "status":
            print(json.dumps(p.flywheel.status(), ensure_ascii=False, indent=1, default=str))
            return 0
        if args.cmd == "tick":
            stages = [x for x in args.stages.split(",") if x] or None
            print(json.dumps(p.flywheel.tick(stages), ensure_ascii=False, indent=1, default=str))
            return 0
        kw = {}
        if args.limit is not None and args.stage in ("precision", "reflect"):
            kw["limit"] = args.limit
        if args.max_states is not None and args.stage == "precision":
            kw["max_states"] = args.max_states
        out = p.flywheel.run_stage(args.stage, trigger="cli", **kw)
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
        return 0 if out["status"] in ("ok", "skipped") else 1
    finally:
        p.flywheel.stop()


if __name__ == "__main__":
    sys.exit(main())
