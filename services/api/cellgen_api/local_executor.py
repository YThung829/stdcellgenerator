"""Running experiment runs inside the API process when there is no broker.

Celery plus Redis is the production path: runs survive an API restart and
spread over machines. A laptop without Redis used to leave every run
``pending`` for ever. This pool is the fallback: a small thread pool (two runs
at a time by default -- a CP-SAT solve already uses several cores) that drives
the same ``RunExecutor`` the Celery worker uses, so workspaces, plugin
artifacts, the log file and result collection are identical.

What the Celery path gets from Redis, this one does locally:

* live log -- the executor flushes each line to ``run.log``; the log endpoint
  tails that file while the run is live here (``is_live``);
* cancel -- the executor is in this process, so ``cancel`` calls it directly;
* finish -- ``on_finish`` callbacks fire with the stored run record (the
  platform bridge imports the run as an episode from there).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loguru import logger

from cellgen_api.store import Store

RUNS = "runs"


def _executor_class():
    """The worker's executor when importable; it is the one source of truth."""
    try:
        from cellgen_worker.executor import RunExecutor, RunSpec

        return RunExecutor, RunSpec
    except ImportError:  # pragma: no cover - worker package not installed
        # Same file, loaded from the checkout: no second copy of the run logic.
        import importlib.util
        import sys

        path = Path(__file__).resolve().parents[2] / "worker" / "cellgen_worker" / "executor.py"
        spec = importlib.util.spec_from_file_location("_cellgen_worker_executor", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod.RunExecutor, mod.RunSpec


class LocalRunPool:
    kind = "in-process"

    def __init__(self, store: Store, *, engine_src: Path, run_root: Path, max_workers: int = 2,
                 on_finish: list[Callable[[dict], None]] | None = None):
        self.store = store
        self.engine_src = Path(engine_src)
        self.run_root = Path(run_root)
        self.max_workers = max(1, int(max_workers))
        self.on_finish: list[Callable[[dict], None]] = list(on_finish or [])
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="cellgen-run")
        self._lock = threading.Lock()
        self._active: dict[str, object] = {}     # run_id -> RunExecutor (running)
        self._queued: set[str] = set()           # submitted, not started
        self._futures: dict[str, object] = {}

    # ------------------------------------------------------------ status
    def info(self) -> dict:
        with self._lock:
            return {"kind": self.kind, "max_workers": self.max_workers,
                    "running": sorted(self._active), "queued": sorted(self._queued)}

    def is_live(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._active or run_id in self._queued

    # ---------------------------------------------------------- dispatch
    def submit(self, payload: dict) -> None:
        run_id = payload["run_id"]
        log_path = self.run_root / run_id / "run.log"
        record = self.store.get(RUNS, run_id) or {"_id": run_id}
        self.store.put(RUNS, run_id, {**record, "executor": self.kind, "log_path": str(log_path)})
        with self._lock:
            self._queued.add(run_id)
            self._futures[run_id] = self._pool.submit(self._run, payload)

    def wait(self, run_id: str, timeout: float | None = None) -> None:
        """Block until a run submitted here finishes (tests, CLI)."""
        fut = self._futures.get(run_id)
        if fut is not None:
            fut.result(timeout=timeout)

    def _run(self, payload: dict) -> dict | None:
        run_id = payload["run_id"]
        RunExecutor, RunSpec = _executor_class()
        executor = RunExecutor()
        with self._lock:
            self._queued.discard(run_id)
            record = self.store.get(RUNS, run_id) or {"_id": run_id}
            if record.get("status") == "cancelled":
                # Cancelled while it waited for a slot: never start it.
                return record
            self._active[run_id] = executor
        try:
            spec = RunSpec(
                run_id=run_id, cell=payload["cell"], preset=payload["preset"],
                engine_src=self.engine_src, run_root=self.run_root / run_id,
                experiment_id=payload.get("experiment_id", ""),
                overrides=payload.get("overrides", []), artifact=payload.get("artifact"),
                max_time=payload.get("max_time"))
            self.store.put(RUNS, run_id, {**record, "status": "running", "started_at": time.time(),
                                          "output_dir": str(spec.output_dir)})
            try:
                result = executor.run(spec)
                result_doc = result.to_dict()
                status = "cancelled" if result.cancelled else ("done" if result.ok else "failed")
                solver_status = result.status
            except Exception as exc:  # the run fails, the API does not
                logger.exception(f"[{run_id}] in-process run crashed")
                result_doc = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                status, solver_status = "failed", "ERROR"
        finally:
            with self._lock:
                self._active.pop(run_id, None)
        record = self.store.get(RUNS, run_id) or record
        doc = {**record, **result_doc, "_id": run_id, "status": status, "solver_status": solver_status,
               "finished_at": time.time()}
        self.store.put(RUNS, run_id, doc)
        logger.info(f"[{run_id}] {status} ({solver_status}) in-process")
        for hook in self.on_finish:
            try:
                hook(doc)
            except Exception:
                logger.exception(f"[{run_id}] finish hook failed")
        return doc

    # ------------------------------------------------------------ cancel
    def cancel(self, run_id: str) -> bool:
        """Stop a run held here. True when this pool owned it."""
        with self._lock:
            executor = self._active.get(run_id)
            queued = run_id in self._queued
        if executor is not None:
            executor.cancel()
            return True
        if queued:
            record = self.store.get(RUNS, run_id) or {"_id": run_id}
            self.store.put(RUNS, run_id, {**record, "status": "cancelled", "cancelled": True})
            return True
        return False

    def shutdown(self) -> None:
        for run_id in list(self._active):
            self.cancel(run_id)
        self._pool.shutdown(wait=False, cancel_futures=True)
