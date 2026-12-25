"""Auto-exploration (cold start) and the fixed-test-set evaluation.

Exploration: perturb real cells into harder or different problems (tighter
time limits, no dummy slots, different cost weights, M2 limit off) and let a
high-epsilon policy try action combinations, ``operator=auto_explore``. Idle
compute turns into (state, action, Δ) samples -- including the failures the
predictor needs.

Evaluation: a fixed list of tasks that never enters training (episodes are
created with ``split='test'``). Variants are compared on verifier pass rate,
steps to finish, and improvement per step -- the only way to show the local
model is actually becoming an expert.
"""

from __future__ import annotations

import json
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from cellgen_platform.agent import LocalAgent, ScriptedPolicy
from cellgen_platform.db import dumps, loads, now

PERTURBATIONS = [
    {},
    {"time_limit": 15},
    {"overrides": {"insert_num_db": 0}},
    {"overrides": {"insert_num_db": 2}},
    {"overrides": {"via_cost": 6}},
    {"overrides": {"metal_cost": 3}},
    {"overrides": {"limit_m2_usage": False}},
    {"overrides": {"close_in_low_degree_net": True}},
]

DEFAULT_TEST_SET = [
    {"preset": "FinFET_4T_SH", "cell": c} for c in
    ("INV_X2", "NAND2_X1", "NOR2_X1", "AOI21_X1", "OAI21_X1", "NAND3_X1")
]


@dataclass
class Job:
    id: str
    kind: str
    total: int
    done: int = 0
    status: str = "running"
    episodes: list = field(default_factory=list)
    error: str = ""
    log: list = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    summary: dict = field(default_factory=dict)

    def view(self):
        return {**{k: getattr(self, k) for k in ("id", "kind", "total", "done", "status", "episodes", "error",
                                                  "started_at", "finished_at", "summary")},
                "log": self.log[-40:]}


class JobManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self._stop: dict[str, threading.Event] = {}

    def start(self, kind: str, total: int, body) -> Job:
        job = Job(id=f"job_{uuid.uuid4().hex[:8]}", kind=kind, total=total)
        stop = threading.Event()
        self.jobs[job.id], self._stop[job.id] = job, stop

        def run():
            try:
                body(job, stop.is_set)
                job.status = "stopped" if stop.is_set() else "done"
            except Exception as exc:
                logger.exception(f"{kind} job failed")
                job.status, job.error = "error", str(exc)
            finally:
                job.finished_at = time.time()

        threading.Thread(target=run, daemon=True, name=job.id).start()
        return job

    def stop(self, job_id: str) -> bool:
        if job_id in self._stop:
            self._stop[job_id].set()
            return True
        return False


def explore(platform, job: Job, should_stop, *, cells: list[str], preset: str, episodes: int,
            epsilon: float = 0.5, seed: int = 0) -> None:
    rng = random.Random(seed)
    svc = platform.service
    for i in range(episodes):
        if should_stop():
            return
        cell = rng.choice(cells)
        pert = rng.choice(PERTURBATIONS)
        cfg = {"preset": preset, "cell": cell, "time_limit": pert.get("time_limit", 30),
               "overrides": pert.get("overrides", {})}
        ep = svc.create_episode(task=f"explore {cell} with {json.dumps(pert) or 'defaults'}",
                                operator="auto_explore", config=cfg, tags=["explore"])
        job.episodes.append(ep["id"])
        policy = ScriptedPolicy(max_tries=3, rng=rng, epsilon=epsilon, operator="auto_explore")
        try:
            policy.run(svc, ep["id"], platform.predictor, on_step=lambda s: job.log.append(f"{ep['id']}: {s}"),
                       should_stop=should_stop)
        except Exception as exc:
            job.log.append(f"{ep['id']}: failed {exc}")
            svc.close(ep["id"], "abandoned", str(exc), "auto_explore")
        job.done = i + 1


def test_set(path: Path) -> list[dict]:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULT_TEST_SET, indent=2), encoding="utf-8")
    return DEFAULT_TEST_SET


VARIANTS = {
    "scripted": "deterministic baseline policy (no LLM)",
    "llm_pure": "local LLM, no brains",
    "llm_explicit": "local LLM + explicit brain",
    "llm_both": "local LLM + explicit + implicit brain",
}


def evaluate(platform, job: Job, should_stop, *, variant: str, tasks: list[dict], max_steps: int = 10) -> None:
    svc = platform.service
    eval_id = f"ev_{uuid.uuid4().hex[:8]}"
    platform.db.execute("INSERT INTO eval_runs (id, created_at, variant) VALUES (?,?,?)", (eval_id, now(), variant))
    for i, t in enumerate(tasks):
        if should_stop():
            break
        ep = svc.create_episode(task=f"Reach a verified layout of {t['cell']} with the lowest objective.",
                                operator="local_model", config={**t, "time_limit": t.get("time_limit", 60)},
                                split="test", tags=[f"eval:{variant}", eval_id])
        job.episodes.append(ep["id"])
        try:
            if variant == "scripted":
                ScriptedPolicy(max_tries=3).run(svc, ep["id"], platform.predictor, should_stop=should_stop)
            else:
                agent = LocalAgent(svc, platform.knowledge, platform.predictor, platform.chat_client(),
                                   max_steps=max_steps, epsilon=0.0,
                                   use_explicit=variant in ("llm_explicit", "llm_both"),
                                   use_implicit=variant == "llm_both")
                agent.run(ep["id"], ep["task"], should_stop=should_stop)
        except Exception as exc:
            job.log.append(f"{t['cell']}: {exc}")
            svc.close(ep["id"], "abandoned", str(exc), "local_model")
        job.done = i + 1
    job.summary = summarize_eval(platform, job.episodes)
    platform.db.execute("UPDATE eval_runs SET summary=?, episodes=?, status='done' WHERE id=?",
                        (dumps(job.summary), dumps(job.episodes), eval_id))
    # F8: every evaluation is written back, so the flywheel and the UI see it next to the gate decisions.
    try:
        from cellgen_platform import promotions
        promotions.record(platform.db, "eval", eval_id, "kept", f"held-out evaluation of {variant}",
                          {"variant": variant, **job.summary})
    except Exception:
        logger.exception("could not record the evaluation")


def summarize_eval(platform, episode_ids: list[str]) -> dict:
    svc = platform.service
    n = passed = steps = 0
    improvements = []
    for eid in episode_ids:
        ep = svc.episode(eid, full=True)
        n += 1
        best = ep["state"]["best_result"]
        passed += bool(best and best["verifier"].get("pass"))
        acts = [e for e in ep["events"] if e["kind"] == "action"]
        steps += len(acts)
        objs = [e["result"]["objective"] for e in ep["events"]
                if e.get("result") and e["result"]["status"] in ("OPTIMAL", "FEASIBLE")]
        if len(objs) >= 2 and objs[0]:
            improvements.append((objs[0] - min(objs)) / abs(objs[0]) / max(1, len(acts)))
    return {"episodes": n, "verifier_pass_rate": round(passed / n, 3) if n else None,
            "avg_steps": round(steps / n, 2) if n else None,
            "avg_improvement_per_step": round(sum(improvements) / len(improvements), 5) if improvements else 0.0}


def eval_history(db) -> list[dict]:
    rows = db.query("SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT 50")
    for r in rows:
        r["summary"] = loads(r["summary"], {})
        r["episodes"] = loads(r["episodes"], [])
    return rows
