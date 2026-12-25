"""Background jobs of the weight tier: a subprocess (training, serving) or a thread (evaluation).

A job's log goes to a file; ``view()`` returns its tail and, for training,
the step and total parsed from the ``STEP i/N`` lines train_qlora.py prints.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

_STEP = re.compile(r"STEP (\d+)/(\d+)(?: loss=([0-9.]+))?")


@dataclass
class Job:
    id: str
    kind: str                     # train | serve | eval | export
    version: str | None
    log_path: Path
    status: str = "running"       # running | done | failed | stopped
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    returncode: int | None = None
    result: dict = field(default_factory=dict)
    error: str = ""
    proc: subprocess.Popen | None = None

    def lines(self) -> list[str]:
        """The whole log, without blank lines and the model loader's progress bar."""
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        return [ln for ln in text.replace("\r", "\n").split("\n")
                if ln.strip() and not ln.lstrip().startswith("Loading weights")]

    def tail(self, n: int = 30) -> list[str]:
        return self.lines()[-n:]

    def progress(self) -> dict:
        step = total = loss = None
        for ln in reversed(self.tail(200)):
            m = _STEP.search(ln)
            if m:
                step, total = int(m.group(1)), int(m.group(2))
                loss = float(m.group(3)) if m.group(3) else None
                break
        return {"step": step, "total": total, "loss": loss}

    def view(self, lines: int = 30) -> dict:
        return {"id": self.id, "kind": self.kind, "version": self.version, "status": self.status,
                "started_at": self.started_at, "finished_at": self.finished_at, "returncode": self.returncode,
                "error": self.error, "result": self.result, **self.progress(), "log_tail": self.tail(lines)}


class JobRegistry:
    def __init__(self, log_dir: Path):
        self.log_dir = Path(log_dir)
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def _new(self, kind: str, version: str | None, log_path: Path | None) -> Job:
        jid = f"wj_{uuid.uuid4().hex[:8]}"
        path = Path(log_path) if log_path else self.log_dir / f"{jid}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        job = Job(id=jid, kind=kind, version=version, log_path=path)
        with self._lock:
            self.jobs[jid] = job
        return job

    def run_process(self, kind: str, cmd: list[str], *, version: str | None = None, log_path: Path | None = None,
                    cwd: Path | None = None, env: dict | None = None,
                    on_exit: Callable[[Job], None] | None = None, popen=None) -> Job:
        """Start ``cmd`` with stdout+stderr to the job's log; ``on_exit(job)`` runs when it ends."""
        job = self._new(kind, version, log_path)
        log = open(job.log_path, "a", encoding="utf-8")
        log.write(f"$ {' '.join(map(str, cmd))}\n")
        log.flush()
        try:
            job.proc = (popen or subprocess.Popen)([str(c) for c in cmd], stdout=log, stderr=subprocess.STDOUT,
                             cwd=str(cwd) if cwd else None, env=env)
        except Exception as exc:
            log.close()
            job.status, job.error, job.finished_at = "failed", f"{type(exc).__name__}: {exc}", time.time()
            if on_exit:
                on_exit(job)
            return job

        def wait():
            try:
                job.returncode = job.proc.wait()
            finally:
                log.close()
            if job.status == "running":
                job.status = "done" if job.returncode == 0 else "failed"
            if job.status == "failed" and not job.error:
                job.error = f"exit code {job.returncode}"
            job.finished_at = time.time()
            if on_exit:
                try:
                    on_exit(job)
                except Exception as exc:
                    job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"

        threading.Thread(target=wait, daemon=True, name=job.id).start()
        return job

    def run_thread(self, kind: str, fn: Callable[[Job], dict], *, version: str | None = None) -> Job:
        """Run ``fn(job)`` in a thread; its return value becomes ``job.result``."""
        job = self._new(kind, version, None)

        def body():
            try:
                job.result = fn(job) or {}
                job.status = "done"
            except Exception as exc:
                job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
                with open(job.log_path, "a", encoding="utf-8") as f:
                    f.write(f"error: {job.error}\n")
            finally:
                job.finished_at = time.time()

        threading.Thread(target=body, daemon=True, name=job.id).start()
        return job

    def get(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(f"沒有這個工作：{job_id}")
        return job

    def stop(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job.proc and job.proc.poll() is None:
            job.status = "stopped"
            job.proc.terminate()
            return True
        return False

    def list(self) -> list[dict]:
        return [j.view(lines=3) for j in sorted(self.jobs.values(), key=lambda j: -j.started_at)]
