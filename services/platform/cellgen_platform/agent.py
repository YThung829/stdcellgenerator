"""The local agent: an LLM that drives the Action API, informed by both brains.

Talks to any OpenAI-compatible chat endpoint -- Ollama (``qwen3:8b`` by
default), or Agent Lightning's API gateway during RL training (when
``AGL_OPENAI_BASE_URL`` is set the agent uses it, which is the only change
AGL needs). Every tool call goes through ``ActionService.execute`` with
``operator="local_model"``; every message is stored in the dialogue layer.

Each turn the agent is given:

* the state summary (feature layer, as text),
* the explicit brain's context: matching playbook entries and similar cases,
* the implicit brain's ranking of candidate actions, with an epsilon chance
  that the hint deliberately promotes an unranked/low-ranked action
  (exploration -- the recommendation layer of the RL loop).

``ScriptedPolicy`` is a deterministic, LLM-free policy with the same
interface: used by tests, by the auto-explorer, and as the baseline in
evaluation.
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

import httpx
from loguru import logger

from cellgen_platform import actions as A

SYSTEM_PROMPT = """You are a standard-cell layout expert operating a CP-SAT place-and-route engine through tools.
You never move geometry yourself: you change the solver's model (pin transistors, mirror them, allow dummy
diffusion breaks, change routing cost weights, relax or add constraint blocks) and then solve.

How to work:
1. Read the state (query_state) and the knowledge base (query_knowledge) before acting.
2. Configuration actions (set_objective_weights, enable_dummy_slots, set_solver_option, set_hint, fix_instances,
   enable_mirror, relax_rule, add_block) do not solve; follow them with a solving action.
3. Solving actions: solve_full, solve_placement_only, route_with_placement (re-route on the current placement),
   resolve_window (free one region, keep the rest).
4. Lower objective is better. "objective" is the SCORE: the layout re-costed with the architecture's
   reference edge costs. Cost weights change how the solver searches, not how you are graded, so cheap vias
   do not lower your score by themselves; "solver_objective" is the solver's own number.
   A step that loses feasibility or fails the verifier is a regression: undo it.
5. Prefer playbook entries marked VERIFIED. Entries marked UNPROVEN are untested ideas: try one when nothing
   verified applies, and name its id in your note when you do. Avoid entries marked AVOID.
   New rules are composed, never coded: compose_block takes a constraint-algebra spec (read the page
   algebra/README via query_knowledge first). An invalid spec is refused before solving.
6. The process is fixed: you cannot add tracks or change pitch. If the cell is INFEASIBLE on this process:
   enable_mirror and fix_instances need a feasible solution to pin from, so before the first feasible solve
   use enable_dummy_slots count 2 and solve (count 4 only if 2 failed and the error does not say more dummies
   rarely help). Once you have a verified layout, try placement changes to drop the dummies and keep whichever
   verified layout scores lower. If nothing routes, use relax_rule once to find the blocking rule, undo it,
   and finish as abandoned naming that rule.
7. relax_rule is a probe, not a fix: a relaxed rule fails the verifier. Restore it (undo) before you finish.
8. When you cannot improve further, or after a few non-improving tries, call finish with an honest outcome.
Keep reasoning short. Call one tool at a time."""


@dataclass
class AgentRun:
    id: str
    episode_id: str
    model: str
    status: str = "running"         # running | done | error | stopped
    steps: int = 0
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    log: list[str] = field(default_factory=list)

    def view(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "episode_id", "model", "status", "steps", "error",
                                               "started_at", "finished_at")} | {"log": self.log[-50:]}


class ChatClient:
    """Minimal OpenAI-compatible client (httpx; no SDK dependency)."""

    def __init__(self, base_url: str, model: str, api_key: str = "ollama", timeout: float = 600,
                 num_ctx: int | None = None):
        self.base_url = os.environ.get("AGL_OPENAI_BASE_URL") or base_url
        self.model = model
        self.api_key = os.environ.get("AGL_KEY") or api_key
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.last_usage: dict = {}
        # Ollama's OpenAI-compatible endpoint cannot set the context size, its
        # native one can. Behind a training gateway (AGL) stay on /v1.
        self.ollama_root = None
        if num_ctx and not os.environ.get("AGL_OPENAI_BASE_URL"):
            root = self.base_url.rstrip("/")
            root = root[:-3] if root.endswith("/v1") else root
            if ":11434" in root or os.environ.get("CELLGEN_LLM_OLLAMA") == "1":
                self.ollama_root = root

    def chat(self, messages: list[dict], tools: list[dict] | None = None, temperature: float = 0.3) -> dict:
        if self.ollama_root:
            return self._chat_ollama(messages, tools, temperature)
        body = {"model": self.model, "messages": messages, "temperature": temperature, "stream": False}
        if tools:
            body["tools"] = tools
        r = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, timeout=self.timeout,
                       headers={"Authorization": f"Bearer {self.api_key}"})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]

    def _chat_ollama(self, messages: list[dict], tools: list[dict] | None, temperature: float) -> dict:
        """Ollama /api/chat with num_ctx; returns an OpenAI-shaped message."""
        native = []
        for m in messages:
            n = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("tool_calls"):
                n["tool_calls"] = [{"function": {"name": c["function"]["name"], "arguments": (
                    json.loads(c["function"]["arguments"]) if isinstance(c["function"].get("arguments"), str)
                    else c["function"].get("arguments") or {})}} for c in m["tool_calls"]]
            if m["role"] == "tool" and m.get("name"):
                n["tool_name"] = m["name"]
            native.append(n)
        body = {"model": self.model, "messages": native, "stream": False,
                "options": {"temperature": temperature, "num_ctx": self.num_ctx}}
        if tools:
            body["tools"] = tools
        r = httpx.post(f"{self.ollama_root}/api/chat", json=body, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        self.last_usage = {"prompt_tokens": data.get("prompt_eval_count"), "completion_tokens": data.get("eval_count"),
                           "num_ctx": self.num_ctx}
        msg = data.get("message") or {}
        out = {"role": "assistant", "content": msg.get("content") or ""}
        calls = msg.get("tool_calls") or []
        if calls:
            out["tool_calls"] = [{"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                  "function": {"name": c["function"]["name"],
                                               "arguments": json.dumps(c["function"].get("arguments") or {})}}
                                 for c in calls]
        return out

    def complete(self, prompt: str) -> str:
        return self.chat([{"role": "user", "content": prompt}]).get("content") or ""

    def ping(self) -> dict:
        """Reachability without loading a model: list models only."""
        root = self.base_url.rstrip("/")
        out = {"base_url": root, "model": self.model}
        try:
            r = httpx.get(f"{root}/models", timeout=5)
            r.raise_for_status()
            names = [m.get("id") for m in r.json().get("data", [])]
            out.update(reachable=True, models=names, model_available=self.model in names)
        except Exception as exc:
            out.update(reachable=False, error=str(exc))
        return out


class ScriptedPolicy:
    """A deterministic baseline: solve, then try the predictor's best moves, keep what helps."""

    name = "scripted"

    def __init__(self, max_tries: int = 4, rng: random.Random | None = None, epsilon: float = 0.0,
                 operator: str = "local_model"):
        self.max_tries = max_tries
        self.rng = rng or random.Random(0)
        self.epsilon = epsilon
        self.operator = operator

    def run(self, service, episode_id: str, predictor=None, on_step=None, should_stop=lambda: False) -> None:
        op = self.operator
        st = service.state(episode_id)
        if not st["last_result"]:
            service.execute(episode_id, "solve_full", {}, op)
            on_step and on_step("solve_full")
        tried = set()
        for _ in range(self.max_tries):
            if should_stop():
                return
            st = service.state(episode_id)
            ranking = predictor.rank(st) if predictor else [{"action": a, "params": p} for a, p in A.CANDIDATES]
            ranking = [r for r in ranking if (r["action"], json.dumps(r["params"], sort_keys=True)) not in tried
                       and r["action"] != "solve_full"]
            if not ranking:
                break
            pick = self.rng.choice(ranking) if self.rng.random() < self.epsilon else ranking[0]
            tried.add((pick["action"], json.dumps(pick["params"], sort_keys=True)))
            before = st["config"]
            try:
                out = service.execute(episode_id, pick["action"], pick["params"], op)
                if not A.REGISTRY[pick["action"]].solves:
                    out = service.execute(episode_id, "solve_full", {}, op)
            except Exception as exc:
                on_step and on_step(f"{pick['action']} rejected: {exc}")
                continue
            on_step and on_step(f"{pick['action']} {pick['params']} -> {out['result']['status']} "
                                f"{out['result']['objective']}")
            d = (out.get("result") or {}).get("delta") or {}
            if d.get("feasibility_lost") or (d.get("objective") or 0) > 0:
                # Undo: restore the previous knobs through actions (no back door).
                _restore(service, episode_id, before, op)
        best = service.state(episode_id)["best_result"]
        ok = bool(best and best["verifier"].get("pass"))
        service.execute(episode_id, "finish", {"outcome": "success" if ok else "abandoned",
                                               "summary": f"scripted policy; best objective {best and best['objective']}"}, op)


def _restore(service, episode_id: str, cfg: dict, op: str) -> None:
    ov = cfg.get("overrides", {})
    # Unset weights go back to the architecture's own cost model.
    weights = {k: ov.get(k) for k in ("metal_cost", "via_cost", "virtual_edge_cost")}
    service.execute(episode_id, "set_objective_weights", {**weights, "reset_others": True}, op,
                    note="undo regression")
    if "insert_num_db" in ov:
        service.execute(episode_id, "enable_dummy_slots", {"count": ov["insert_num_db"]}, op, note="undo")
    for key in ("limit_m2_usage", "close_in_low_degree_net"):
        if key in ov:
            service.execute(episode_id, "set_solver_option", {"key": key, "value": ov[key]}, op, note="undo")


class LocalAgent:
    def __init__(self, service, knowledge, predictor, client: ChatClient, *,
                 max_steps: int = 12, epsilon: float = 0.1, use_explicit: bool = True,
                 use_implicit: bool = True):
        self.service = service
        self.knowledge = knowledge
        self.predictor = predictor
        self.client = client
        self.max_steps = max_steps
        self.epsilon = epsilon
        self.use_explicit = use_explicit
        self.use_implicit = use_implicit
        # An ablation must remove the brain, not only its briefing: without the
        # explicit brain there is no query_knowledge, without the implicit one
        # no predict_effects.
        self.blocked = ({"query_knowledge"} if not use_explicit else set()) | \
                       ({"predict_effects"} if not use_implicit else set())
        self.tools = [t for t in A.tool_schemas() if t["function"]["name"] not in self.blocked]

    def brief(self, episode_id: str) -> str:
        st = self.service.state(episode_id)
        parts = [st["summary"]]
        if self.use_explicit and self.knowledge is not None:
            parts.append(self.knowledge.context_for_agent(st))
        if self.use_implicit and self.predictor is not None and st["last_result"]:
            ranking = [r for r in self.predictor.rank(st) if r["score"] is not None][:4]
            if ranking:
                if random.random() < self.epsilon:
                    pick = random.choice(A.CANDIDATES)
                    parts.append(f"Exploration this turn: consider {pick[0]} {json.dumps(pick[1])} even if unranked.")
                parts.append("Effect predictor (expected relative objective change; negative is better):")
                for r in ranking:
                    parts.append(f"  {r['chain']}: {r['expected_rel_delta']:+.1%} "
                                 f"(P feasible {r['p_feasible']}, {r['source']})"
                                 if r["expected_rel_delta"] is not None else f"  {r['chain']}: unknown")
        return "\n\n".join(parts)

    def run(self, episode_id: str, task: str, run: AgentRun | None = None, should_stop=lambda: False,
            close_on_stop: bool = True) -> None:
        """Work the episode until finish, the step limit, or a stop request.

        A stop from a background job closes the episode (nobody is there to
        continue it). A stop from the workbench (close_on_stop=False) leaves it
        open: the person who pressed stop takes over from the same state.
        """
        svc = self.service
        msgs = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Task: {task}\n\nCurrent situation:\n{self.brief(episode_id)}"}]
        for m in msgs:
            svc.record_message(episode_id, m["role"], m["content"], model=self.client.model)
        for step in range(self.max_steps):
            if should_stop():
                if close_on_stop:
                    svc.close(episode_id, "abandoned", "stopped by user", "local_model")
                return
            reply = self.client.chat(msgs, self.tools)
            usage = getattr(self.client, "last_usage", None) or {}
            if usage.get("prompt_tokens") and usage.get("num_ctx") and usage["prompt_tokens"] > 0.9 * usage["num_ctx"]:
                # Past this point Ollama drops the oldest tokens -- the system prompt first.
                logger.warning(f"[{episode_id}] prompt {usage['prompt_tokens']} tokens near context {usage['num_ctx']}")
                if run:
                    run.log.append(f"warning: prompt {usage['prompt_tokens']} tokens near the {usage['num_ctx']} context")
            content = _strip_think(reply.get("content") or "")
            calls = reply.get("tool_calls") or []
            svc.record_message(episode_id, "assistant", content, tool_calls=calls or None, model=self.client.model)
            msgs.append({"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})})
            if run:
                run.steps = step + 1
                run.log.append(f"assistant: {content[:200]}" + (f" [{len(calls)} tool call(s)]" if calls else ""))
            if not calls:
                if svc.episode(episode_id)["status"] == "open":
                    msgs.append({"role": "user", "content": "Use a tool, or call finish if you are done."})
                    svc.record_message(episode_id, "user", msgs[-1]["content"])
                    continue
                return
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                try:
                    args = fn.get("arguments") or {}
                    args = json.loads(args) if isinstance(args, str) else args
                    if name in self.blocked:
                        raise ValueError(f"{name} is not available in this run")
                    out = svc.execute(episode_id, name, args, "local_model", note=content[:500])
                    payload = _compact(out)
                    if (out.get("result") or {}).get("status"):
                        payload["state"] = self.brief(episode_id)
                except Exception as exc:
                    payload = {"error": str(exc)[:800]}
                text = json.dumps(payload, ensure_ascii=False, default=str)[:6000]
                cid = call.get("id") or f"call_{uuid.uuid4().hex[:6]}"
                msgs.append({"role": "tool", "tool_call_id": cid, "name": name, "content": text})
                svc.record_message(episode_id, "tool", text, tool_call_id=cid, name=name)
                if run:
                    run.log.append(f"tool {name}: {text[:200]}")
                if name == "finish" and "error" not in payload:
                    return
        # Out of steps. A verified layout found on the way is still the
        # episode's result: close with it rather than calling the work abandoned.
        best = svc.state(episode_id)["best_result"]
        if best and best["verifier"].get("pass"):
            svc.close(episode_id, "success",
                      f"step limit {self.max_steps} reached; best verified objective {best['objective']}"
                      f" (step {best['seq']})", "local_model")
        else:
            svc.close(episode_id, "abandoned", f"step limit {self.max_steps} reached, nothing verified",
                      "local_model")


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _compact(out: dict) -> dict:
    if "response" in out:
        return {"action": out["action"], "response": out["response"]}
    res = out.get("result") or {}
    short = {"action": out["action"], "status": res.get("status"), "objective": res.get("objective"),
             "solver_objective": res.get("solver_objective"),
             "delta": res.get("delta"), "verifier_pass": (res.get("verifier") or {}).get("pass"),
             "error": res.get("error") or None} if res else {"action": out["action"], "ok": True}
    if out.get("notice"):
        short["notice"] = out["notice"]
    return short


class AgentManager:
    """Runs agents in background threads so the UI can watch them work."""

    def __init__(self):
        self.runs: dict[str, AgentRun] = {}
        self._stop: dict[str, threading.Event] = {}

    def start(self, episode_id: str, model: str, target) -> AgentRun:
        run = AgentRun(id=f"ar_{uuid.uuid4().hex[:8]}", episode_id=episode_id, model=model)
        stop = threading.Event()
        self.runs[run.id] = run
        self._stop[run.id] = stop

        def body():
            try:
                target(run, stop.is_set)
                run.status = "stopped" if stop.is_set() else "done"
            except Exception as exc:
                logger.exception(f"agent run {run.id} failed")
                run.status, run.error = "error", str(exc)
            finally:
                run.finished_at = time.time()

        threading.Thread(target=body, daemon=True, name=run.id).start()
        return run

    def stop(self, run_id: str) -> bool:
        ev = self._stop.get(run_id)
        if ev:
            ev.set()
        return bool(ev)
