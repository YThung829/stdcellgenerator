"""Solving a ModelConfig with the engine.

Reuses the experiment worker's ``RunExecutor`` -- workspace layout, plugin
artifacts, log streaming, result collection -- rather than a second copy of
that logic. Two additions: an uploaded netlist (``--cdl``) and cancellation
that also works on Windows, where process groups do not exist.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from cellgen_worker.executor import RunExecutor, RunSpec
from loguru import logger

from cellgen_platform.layout import metal_layers, parse_res
from cellgen_platform.modelconfig import ModelConfig


@dataclass
class SolveOutcome:
    run_id: str
    status: str
    ok: bool
    objective: float | None
    walltime: float | None
    metrics: dict = field(default_factory=dict)
    artifacts: dict = field(default_factory=dict)
    layout: dict | None = None
    error: str = ""
    plugin_deltas: list = field(default_factory=list)


class _Executor(RunExecutor):
    def __init__(self, cdl: Path | None, on_log=None):
        super().__init__(on_log=on_log)
        self.cdl = cdl

    def command(self, spec, plugin_dir):
        cmd = super().command(spec, plugin_dir)
        if self.cdl is not None:
            cmd += ["--cdl", str(self.cdl)]
        return cmd

    def cancel(self, grace: float = 10.0) -> bool:
        if sys.platform != "win32":
            return super().cancel(grace)
        self._cancelled.set()
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        return True


class SolverRunner:
    def __init__(self, engine_src: Path, runs_dir: Path, netlist_dir: Path, max_parallel: int = 2):
        self.engine_src = engine_src
        self.runs_dir = runs_dir
        self.netlist_dir = netlist_dir
        self._slots = threading.Semaphore(max_parallel)
        self._active: dict[str, _Executor] = {}

    def solve(self, config: ModelConfig, on_log=None, run_id: str | None = None) -> SolveOutcome:
        run_id = run_id or f"pr_{uuid.uuid4().hex[:10]}"
        cdl = None
        if config.netlist_id:
            cdl = self.netlist_dir / f"{config.netlist_id}.cdl"
        spec = RunSpec(
            run_id=run_id, cell=config.cell, preset=config.preset,
            engine_src=self.engine_src, run_root=self.runs_dir / run_id,
            overrides=config.engine_overrides(), artifact=config.artifact(),
            # The limit travels in the overrides (with the seed); passing it
            # here too would only duplicate the flags.
            max_time=None,
        )
        executor = _Executor(cdl, on_log=on_log)
        self._active[run_id] = executor
        with self._slots:
            try:
                result = executor.run(spec)
            finally:
                self._active.pop(run_id, None)

        layout = None
        res = result.artifacts.get("res")
        if res and Path(res).is_file():
            try:
                layout = parse_res(Path(res).read_text(encoding="utf-8", errors="replace"),
                                   metal_layers(self.engine_src, config.preset))
            except Exception:  # a malformed .res must not lose the result
                logger.exception(f"[{run_id}] could not parse {res}")
        status = result.status
        log = result.artifacts.get("log")
        if log and Path(log).is_file():
            # CP-SAT's own verdict (OPTIMAL vs FEASIBLE) is only in the log.
            text = Path(log).read_text(encoding="utf-8", errors="replace")
            found = re.findall(r"^status:\s*(\w+)", text, re.MULTILINE)
            if found:
                status = found[-1]
        if result.ok and status in ("", "ok"):
            status = "FEASIBLE" if result.objective is not None else "UNKNOWN"
        return SolveOutcome(
            run_id=run_id, status=_normalise(status, result.ok), ok=result.ok,
            objective=result.objective, walltime=result.walltime,
            metrics=result.metrics, artifacts=result.artifacts, layout=layout,
            error=result.error, plugin_deltas=result.plugin_deltas,
        )

    def cancel(self, run_id: str) -> bool:
        ex = self._active.get(run_id)
        return bool(ex and ex.cancel())


def _normalise(status: str, ok: bool) -> str:
    s = (status or "").upper()
    if ok:
        return "FEASIBLE" if s in ("", "OK") else s
    if s in ("", "ERROR"):
        return "ERROR"
    return s
