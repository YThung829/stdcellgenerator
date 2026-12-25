"""Experiments: one artifact, many cells, one run each.

An experiment is the unit a person creates; a run is the unit that occupies a
core. Keeping them separate is what lets a 20-cell experiment report progress,
have one cell cancelled, and still be comparable afterwards.

Dispatch goes through Celery when a broker (and a worker) is reachable. When
it is not, the ``executor`` setting decides:

* ``celery`` -- runs are queued as ``pending`` and nothing is lost; a run is
  idempotent, so re-dispatching later is safe;
* ``auto`` (the API's default) or ``in-process`` -- runs execute in a small
  thread pool inside this process (``local_executor.LocalRunPool``), with the
  same executor, log file, cancel and artifacts as the worker.

When a run finishes, ``on_finish`` callbacks get the run as one flat record
(``bridge_record``) -- the platform imports it as an episode (flow F9).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from cellgen_api.store import Store, new_id

EXPERIMENTS = "experiments"
RUNS = "runs"

# Statuses a run moves through. `pending` covers both "queued in Celery" and
# "not dispatched yet"; the difference is `celery_task_id`.
PENDING, RUNNING, DONE, FAILED, CANCELLED = (
    "pending", "running", "done", "failed", "cancelled")
TERMINAL = {DONE, FAILED, CANCELLED}


@dataclass
class ExperimentSpec:
    name: str
    preset: str
    cells: list[str]
    artifact_id: str | None = None
    description: str = ""
    overrides: list[str] = field(default_factory=list)
    # Always set: the engine's own default is no limit, and an experiment that
    # never finishes occupies a worker slot for ever.
    max_time: int = 300


class ExperimentService:
    def __init__(self, store: Store, *, executor: str = "celery", max_workers: int = 2,
                 engine_src=None, run_root=None):
        self.store = store
        if executor not in ("celery", "auto", "in-process"):
            raise ValueError(f"executor must be celery, auto or in-process, not {executor!r}")
        self.mode = executor
        # Called with bridge_record(run) once per finished run.
        self.on_finish: list[Callable[[dict], None]] = []
        self._broker_cache: tuple[float, dict] = (0.0, {})
        self._local = None
        if executor != "celery":
            from cellgen_api.config import settings
            from cellgen_api.local_executor import LocalRunPool

            self._local = LocalRunPool(
                store, engine_src=Path(engine_src or settings.engine_src),
                run_root=Path(run_root or os.environ.get("CELLGEN_RUN_ROOT", settings.data_root / "runs")),
                max_workers=max_workers, on_finish=[self._local_finished])
            self._close_lost_runs()

    def _close_lost_runs(self) -> None:
        """In-process runs die with the API: say so instead of showing them running for ever."""
        for run in self.store.list(RUNS):
            if run.get("executor") == "in-process" and run.get("status") not in TERMINAL:
                # finish_notified: an interrupted run says nothing about the cell, so the
                # platform must not import it as a failure.
                self.store.put(RUNS, run["_id"], {**run, "status": FAILED, "finish_notified": True,
                                                  "error": "API 重新啟動，這個 run 沒有跑完；請再跑一次。"})

    # -- executor --------------------------------------------------------
    def _broker(self) -> dict:
        """Is there a broker, and a worker listening on it? Cached for 30 s."""
        ts, info = self._broker_cache
        if info and time.time() - ts < 30:
            return info
        info = {"broker": False, "workers": 0}
        try:
            import redis

            url = os.environ.get("CELLGEN_REDIS_URL", "redis://127.0.0.1:6379/0")
            redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1).ping()
            info["broker"] = True
            from cellgen_worker.app import app as celery_app

            info["workers"] = len(celery_app.control.ping(timeout=1.0) or [])
        except Exception as exc:
            info["reason"] = str(exc)[:200]
        self._broker_cache = (time.time(), info)
        return info

    def _use_local(self) -> bool:
        if self._local is None:
            return False
        if self.mode == "in-process":
            return True
        b = self._broker()
        return not (b["broker"] and b["workers"])

    def executor_info(self) -> dict:
        """Which executor new runs go to: ``celery`` or ``in-process`` (or ``none``)."""
        b = self._broker() if self.mode != "in-process" else {"broker": None, "workers": None}
        if self._use_local():
            kind = "in-process"
        elif self.mode == "celery" and not b.get("broker"):
            kind = "none"
        else:
            kind = "celery"
        out = {"kind": kind, "mode": self.mode, "broker": b.get("broker"), "workers": b.get("workers")}
        if self._local is not None:
            out.update({k: v for k, v in self._local.info().items() if k != "kind"})
        return out

    def is_live_local(self, run_id: str) -> bool:
        return self._local is not None and self._local.is_live(run_id)

    def wait_local(self, run_id: str, timeout: float | None = None) -> None:
        if self._local is not None:
            self._local.wait(run_id, timeout)

    def shutdown(self) -> None:
        if self._local is not None:
            self._local.shutdown()

    # -- finished runs -> on_finish (the platform bridge) ------------------
    def bridge_record(self, run: dict) -> dict:
        """A run with its experiment's fields, flat: what the platform bridge imports."""
        exp = self.store.get(EXPERIMENTS, run.get("experiment_id", "")) or {}
        artifact = None
        if exp.get("artifact_id"):
            doc = self.store.get("artifacts", exp["artifact_id"])
            artifact = (doc or {}).get("artifact")
        return {
            "id": run["_id"], "experiment_id": run.get("experiment_id"),
            "experiment_name": exp.get("name", ""), "preset": exp.get("preset"),
            "cell": run.get("cell"), "status": run.get("solver_status") or run.get("status"),
            "run_status": run.get("status"), "objective": run.get("objective"),
            "walltime": run.get("walltime"), "metrics": run.get("metrics") or {},
            "overrides": exp.get("overrides") or [], "max_time": exp.get("max_time"),
            "artifact_id": exp.get("artifact_id"), "artifact": artifact,
            "output_dir": run.get("output_dir"), "artifacts": run.get("artifacts") or {},
            "error": run.get("error", ""),
        }

    def _notify(self, run: dict) -> None:
        if not self.on_finish or run.get("finish_notified"):
            return
        self.store.put(RUNS, run["_id"], {**run, "finish_notified": True})
        record = self.bridge_record(run)
        for hook in self.on_finish:
            try:
                hook(record)
            except Exception:
                logger.exception(f"[{run['_id']}] on_finish hook failed")

    def _local_finished(self, run: dict) -> None:
        self._notify(self.store.get(RUNS, run["_id"]) or run)

    def _sync_finished(self, runs: list[dict]) -> None:
        """Runs a Celery worker finished: notify on first sight (idempotent)."""
        if not self.on_finish:
            return
        for r in runs:
            if r.get("status") in TERMINAL and not r.get("finish_notified") \
                    and not self.is_live_local(r["_id"]):
                self._notify(r)

    # -- creation --------------------------------------------------------
    def create(self, spec: ExperimentSpec) -> dict:
        if not spec.cells:
            raise ValueError("an experiment needs at least one cell")

        artifact = None
        if spec.artifact_id:
            doc = self.store.get("artifacts", spec.artifact_id)
            if doc is None:
                raise KeyError(f"no such artifact: {spec.artifact_id}")
            artifact = doc.get("artifact")

        experiment_id = new_id("exp")
        experiment = {
            "_id": experiment_id,
            "name": spec.name,
            "description": spec.description,
            "artifact_id": spec.artifact_id,
            "preset": spec.preset,
            "cells": list(spec.cells),
            "overrides": list(spec.overrides),
            "max_time": spec.max_time,
            "status": PENDING,
            "created_at": time.time(),
        }
        self.store.put(EXPERIMENTS, experiment_id, experiment)

        for cell in spec.cells:
            run_id = new_id("run")
            self.store.put(RUNS, run_id, {
                "_id": run_id,
                "experiment_id": experiment_id,
                "cell": cell,
                "status": PENDING,
                "created_at": time.time(),
            })
            self._dispatch(run_id, experiment, cell, artifact)

        return self.get(experiment_id)

    def _dispatch(self, run_id: str, experiment: dict, cell: str,
                  artifact: dict | None) -> None:
        payload = {
            "run_id": run_id,
            "experiment_id": experiment["_id"],
            "cell": cell,
            "preset": experiment["preset"],
            "overrides": experiment["overrides"],
            "max_time": experiment["max_time"],
            "artifact": artifact,
        }
        if self._use_local():
            self._local.submit(payload)
            return
        try:
            from cellgen_worker.tasks import solve

            async_result = solve.apply_async(
                args=[payload],
                # A run may take hours; the soft limit exists only to catch a
                # solve that has stopped respecting its own cap.
                soft_time_limit=experiment["max_time"] * 4 + 600,
                # Never retry the broker here. Celery's default is to keep
                # trying with a backoff, which turns "Redis is down" into an
                # API request that hangs for minutes instead of a run that is
                # visibly pending.
                retry=False,
            )
            record = self.store.get(RUNS, run_id) or {}
            self.store.put(RUNS, run_id, {**record, "celery_task_id": async_result.id})
        except Exception as exc:
            # No broker, or no worker package installed. The run stays pending
            # rather than being lost, and says why -- or, with a local pool,
            # runs here instead.
            record = self.store.get(RUNS, run_id) or {}
            self.store.put(RUNS, run_id, {**record, "dispatch_error": str(exc)})
            if self._local is not None:
                logger.warning(f"[{run_id}] Celery dispatch failed ({exc}); running in-process")
                self._broker_cache = (0.0, {})
                self._local.submit(payload)
                return
            logger.warning(f"[{run_id}] not dispatched ({exc}); left pending")

    # -- reading ---------------------------------------------------------
    def get(self, experiment_id: str) -> dict | None:
        experiment = self.store.get(EXPERIMENTS, experiment_id)
        if experiment is None:
            return None
        runs = self.runs_of(experiment_id)
        self._sync_finished(runs)
        return {**experiment, "runs": runs, "status": self._roll_up(runs)}

    def list(self) -> list[dict]:
        out = []
        for experiment in self.store.list(EXPERIMENTS):
            runs = self.runs_of(experiment["_id"])
            out.append({**experiment,
                        "status": self._roll_up(runs),
                        "run_count": len(runs),
                        "done_count": sum(1 for r in runs
                                          if r.get("status") in TERMINAL)})
        return out

    def runs_of(self, experiment_id: str) -> list[dict]:
        runs = [r for r in self.store.list(RUNS)
                if r.get("experiment_id") == experiment_id]
        return sorted(runs, key=lambda r: r.get("cell", ""))

    def run(self, run_id: str) -> dict | None:
        record = self.store.get(RUNS, run_id)
        if record is not None:
            self._sync_finished([record])
        return record

    @staticmethod
    def _roll_up(runs: list[dict]) -> str:
        """An experiment's status is derived, never stored.

        Storing it would need every run completion to write back to the parent,
        which is a race between workers for no benefit.
        """
        if not runs:
            return PENDING
        statuses = {r.get("status", PENDING) for r in runs}
        if statuses <= TERMINAL:
            return FAILED if (statuses & {FAILED}) else (
                CANCELLED if statuses == {CANCELLED} else DONE)
        if RUNNING in statuses:
            return RUNNING
        return PENDING

    # -- cancellation ----------------------------------------------------
    def cancel_run(self, run_id: str) -> dict:
        """Ask a run to stop.

        The flag is set in Redis rather than signalling the worker directly:
        the run may be on another machine, and the worker polls for it while
        the solve is going. A run that has not started yet is marked cancelled
        outright so it never begins.
        """
        record = self.store.get(RUNS, run_id)
        if record is None:
            raise KeyError(f"no such run: {run_id}")
        if record.get("status") in TERMINAL:
            return record
        if self._local is not None and self._local.cancel(run_id):
            return self.store.get(RUNS, run_id) or record

        flagged = self._flag_cancel(run_id)
        if record.get("status") == PENDING and not flagged:
            # Nothing is running it and nothing can be told to stop, so the
            # only honest outcome is to mark it cancelled here.
            record = {**record, "status": CANCELLED, "cancelled": True}
            self.store.put(RUNS, run_id, record)
        return record

    def cancel_experiment(self, experiment_id: str) -> list[dict]:
        return [self.cancel_run(r["_id"]) for r in self.runs_of(experiment_id)
                if r.get("status") not in TERMINAL]

    @staticmethod
    def _flag_cancel(run_id: str) -> bool:
        try:
            import redis

            url = os.environ.get("CELLGEN_REDIS_URL", "redis://127.0.0.1:6379/0")
            # Bounded, for the same reason dispatch does not retry: cancelling
            # must fail fast when there is no broker, not block the request.
            client = redis.Redis.from_url(
                url, decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2)
            # Expires so a crashed run cannot leave a flag that cancels a
            # future re-dispatch of the same id.
            client.set(f"run:{run_id}:cancel", "1", ex=24 * 3600)
            return True
        except Exception as exc:
            logger.warning(f"[{run_id}] could not flag cancellation: {exc}")
            return False
