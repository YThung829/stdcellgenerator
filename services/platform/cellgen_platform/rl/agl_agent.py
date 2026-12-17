"""Agent Lightning (v1.0) rollout entry point for the local agent.

Agent Lightning trains an agent *with its real harness*: its Controller starts
the agent once per rollout, its API Gateway sits in front of the policy model
(vLLM) and records every model call as token-level training data, and the
Trainer (verl, GRPO) updates the weights. The agent only has to

1. send its model calls to the gateway -- ``ChatClient`` already prefers
   ``AGL_OPENAI_BASE_URL`` (and ``AGL_KEY``) over the Ollama URL, and
2. report a reward at the end -- done here from the platform's own verdict.

Reward (verifier is the judge, never the CP-SAT objective alone)::

    no verified solution                      -> -1.0
    verified, no improvement over first solve ->  0.1
    verified and improved by fraction f       ->  0.1 + 0.9 * min(1, 5 f)

The task (an item of the dataset from ``/api/platform/datasets/export`` kind
``agl``) arrives as JSON in the env var named by the trainer's ``env_map``.
Configuration for the trainer: see docs/platform-runbook.md §RL.

AGL v1.0 does not run its local runner on native Windows; run the trainer on
Linux/WSL2 with a GPU, and point ``CELLGEN_API_URL`` at this platform.
"""

from __future__ import annotations

import json
import os
import sys

import httpx

API = os.environ.get("CELLGEN_API_URL", "http://localhost:8000").rstrip("/") + "/api/platform"


def reward_of(episode: dict) -> float:
    best = (episode.get("state") or {}).get("best_result")
    if not best or not best.get("verifier", {}).get("pass"):
        return -1.0
    objs = [e["result"]["objective"] for e in episode["events"]
            if e.get("result") and e["result"]["status"] in ("OPTIMAL", "FEASIBLE")
            and e["result"]["objective"] is not None]
    if len(objs) < 2 or not objs[0]:
        return 0.1
    f = max(0.0, (objs[0] - min(objs)) / abs(objs[0]))
    return round(0.1 + 0.9 * min(1.0, 5 * f), 4)


def report_reward(value: float, info: dict) -> None:
    """Send the reward event to the AGL server when running under it; print otherwise.

    AGL injects ``AGL_EVENT_URL`` and ``AGL_KEY`` into each rollout. The event
    body follows the v1.0 event schema (type ``reward``); check it against the
    AGL version you deploy -- this is the one place that would change.
    """
    url = os.environ.get("AGL_EVENT_URL")
    payload = {"type": "reward", "value": value, "info": info}
    if url:
        httpx.post(url, json=payload, timeout=30,
                   headers={"Authorization": f"Bearer {os.environ.get('AGL_KEY', '')}"})
    print(json.dumps(payload))


def rollout(task: dict, max_steps: int = 12) -> float:
    """Run one episode through the platform with the local agent and return its reward."""
    cfg = task.get("config") or {}
    run = httpx.post(f"{API}/agent/runs", timeout=60, json={
        "task": task.get("task") or "Find a verified layout with the lowest objective.",
        "config": cfg, "policy": "llm", "max_steps": max_steps,
        "model": os.environ.get("AGL_MODEL") or os.environ.get("CELLGEN_AGENT_MODEL")}).json()
    import time
    while True:
        st = httpx.get(f"{API}/agent/runs/{run['id']}", timeout=30).json()
        if st["status"] != "running":
            break
        time.sleep(2)
    ep = httpx.get(f"{API}/episodes/{run['episode_id']}", timeout=60).json()
    value = reward_of(ep)
    report_reward(value, {"episode_id": ep["id"], "status": ep["status"]})
    return value


class CellGenAgent:
    """Class form for ``agentlightning.local.agent_class``.

    The controller instantiates the class in a fresh process per rollout; the
    task arrives through the env var named in ``env_map`` (here ``TASK``).
    """

    def __call__(self) -> float:
        task = json.loads(os.environ.get("TASK") or "{}")
        return rollout(task)

    run = __call__


if __name__ == "__main__":
    print(rollout(json.loads(sys.argv[1]) if len(sys.argv) > 1 else {"config": {"cell": "NAND2_X1"}}))
