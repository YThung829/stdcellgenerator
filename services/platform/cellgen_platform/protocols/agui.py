"""AG-UI: one agent run streamed to a front end as SSE events (https://docs.ag-ui.com).

``POST /api/platform/agui`` takes a RunAgentInput::

    {threadId, runId, state, messages, tools, context, forwardedProps}

* ``state``: ``{episode_id}`` continues an episode; ``{cell, preset, netlist_id?,
  netlist_text?, time_limit?}`` opens a new one.
* the last user message is the task text;
* ``forwardedProps.mode``: ``agent`` (default; LocalAgent on the platform's chat
  model, or ``forwardedProps.model``), ``solve`` (one solve_full, no LLM),
  ``scripted`` (a ScriptedLLM playing ``forwardedProps.script``; tests and demos).

The work runs in a worker thread; events cross to the SSE response through a
queue. Wire format: each event is one ``data: <json>`` line and a blank line.
Event order: RUN_STARTED, STATE_SNAPSHOT, then per turn STEP_STARTED /
TEXT_MESSAGE_* / TOOL_CALL_* / TOOL_CALL_RESULT / STATE_DELTA (after a solve) /
CUSTOM "briefing" / STEP_FINISHED, a final STATE_SNAPSHOT, and RUN_FINISHED
(or RUN_ERROR). A client disconnect sets the run's stop flag.

Events are plain dicts in the protocol's camelCase shape (the ``ag-ui-protocol``
package validates them in the tests; it is not needed at run time).
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid

from loguru import logger

from cellgen_platform import agent as AG
from cellgen_platform.protocols import common as C
from cellgen_platform.service import ServiceError

MODES = ("agent", "solve", "scripted")
DEFAULT_SCRIPT = [("solve_full", {}, "先求解一次。"),
                  ("finish", {"outcome": "success", "summary": "scripted run"}, "完成。")]

STATE_SCHEMA = {
    "type": "object",
    "description": "Either continue an episode ({episode_id}) or open one ({cell, preset, ...}).",
    "properties": {
        "episode_id": {"type": "string", "description": "continue this open episode"},
        "cell": {"type": "string", "example": "NAND2_X1"},
        "preset": {"type": "string", "example": "FinFET_4T_SH", "description": "the process"},
        "netlist_id": {"type": "string", "description": "an uploaded netlist (POST /api/platform/netlists)"},
        "netlist_text": {"type": "string", "description": "CDL/SPICE text; saved and used for this run"},
        "time_limit": {"type": "integer", "minimum": 1, "maximum": 3600},
    },
}
SNAPSHOT_SCHEMA = {
    "type": "object",
    "properties": {
        "episode_id": {"type": "string"}, "cell": {"type": "string"}, "preset": {"type": "string"},
        "status": {"type": "string", "enum": ["open", "success", "abandoned", "unverified", "taken_over"]},
        "best_objective": {"type": ["number", "null"]},
        "verified": {"type": "boolean"},
        "checks": {"type": "object", "properties": {k: {"type": ["boolean", "null"]} for k in C.CHECKS}},
        "layout_image_url": {"type": ["string", "null"]},
        "layout_url": {"type": ["string", "null"]},
        "steps": {"type": "integer"}, "metrics": {"type": "object"},
    },
}


def info(p) -> dict:
    return {
        "name": "cellgen-platform",
        "protocol": "ag-ui",
        "endpoint": "/api/platform/agui",
        "description": "標準元件自動佈局 agent：開一個 episode，求解、驗證（求解器、結構、邏輯 LVS），一步一步串流給前端。"
                       " Standard-cell place-and-route agent; every step streams as AG-UI events.",
        "modes": {"agent": "本地模型 agent（LocalAgent）一步一步做", "solve": "一鍵求解，不用 LLM",
                  "scripted": "照腳本跑（測試、展示用）"},
        "default_model": p.settings.llm_model,
        "state_schema": STATE_SCHEMA,
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "forwarded_props": {"mode": list(MODES), "model": "chat model name (cloud names act as cloud_model)",
                            "max_steps": "int, default 12", "finish": "solve mode: close the episode",
                            "script": "scripted mode: [[tool, args, text], ...]"},
        "events": ["RUN_STARTED", "STATE_SNAPSHOT", "STEP_STARTED", "TEXT_MESSAGE_START",
                   "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END", "TOOL_CALL_START", "TOOL_CALL_ARGS",
                   "TOOL_CALL_END", "TOOL_CALL_RESULT", "STATE_DELTA", "CUSTOM", "STEP_FINISHED",
                   "RUN_FINISHED", "RUN_ERROR"],
        "custom_events": {"briefing": "{shown_entry_ids, predictor_version, turn, ranking}",
                          "nudge": "{text}: the early-abandon guard pushed a finish back"},
        "presets": p.presets(),
    }


def _get(d: dict, *names, default=None):
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return default


def task_text(messages: list) -> str:
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):     # multimodal content parts
                c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
            if c:
                return str(c)
    return "Find a verified layout with the lowest objective you can reach."


class AguiRun:
    """One RunAgentInput executed in a worker thread; events go to ``queue`` (None ends it)."""

    def __init__(self, p, body: dict):
        self.p = p
        self.body = body or {}
        self.thread_id = str(_get(self.body, "threadId", "thread_id", default=f"th_{uuid.uuid4().hex[:8]}"))
        self.run_id = str(_get(self.body, "runId", "run_id", default=f"run_{uuid.uuid4().hex[:8]}"))
        self.state = _get(self.body, "state", default={}) or {}
        self.props = _get(self.body, "forwardedProps", "forwarded_props", default={}) or {}
        self.mode = self.props.get("mode") or "agent"
        self.queue: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.episode_id: str | None = None
        self.operator = "local_model"
        self._snap: dict | None = None
        self._msg_for_call: dict[str, str] = {}

    # ------------------------------------------------------------ plumbing
    def emit(self, type_: str, **fields) -> None:
        self.queue.put({"type": type_, "timestamp": int(time.time() * 1000), **fields})

    def start(self) -> "AguiRun":
        threading.Thread(target=self._work, daemon=True, name=f"agui-{self.run_id}").start()
        return self

    def events(self, timeout: float | None = None):
        """Blocking iterator over the events (tests and the sync path)."""
        while True:
            ev = self.queue.get(timeout=timeout)
            if ev is None:
                return
            yield ev

    # ------------------------------------------------------------ the run
    def _work(self) -> None:
        self.emit("RUN_STARTED", threadId=self.thread_id, runId=self.run_id)
        try:
            self._run()
        except ServiceError as exc:
            self.emit("RUN_ERROR", message=str(exc), code=f"http_{exc.status}")
        except Exception as exc:
            logger.exception(f"AG-UI run {self.run_id} failed")
            self.emit("RUN_ERROR", message=f"{type(exc).__name__}: {exc}", code="internal_error")
        finally:
            self.queue.put(None)

    def _run(self) -> None:
        p, svc = self.p, self.p.service
        if self.mode not in MODES:
            raise ServiceError(f"不支援的模式 {self.mode!r}（mode must be one of {MODES}）")
        model = self.props.get("model")
        if self.mode == "agent":
            self.operator = AG.operator_for_model(model or p.settings.llm_model)
        task = task_text(_get(self.body, "messages", default=[]))
        new = False
        if self.state.get("episode_id"):
            self.episode_id = self.state["episode_id"]
            ep = svc.episode(self.episode_id, operator=self.operator)
            if ep["status"] != "open":
                raise ServiceError(f"這個 episode 已經結束（{ep['status']}）；請開新的", 409)
            if self.mode == "solve":
                # No model acts here: the step belongs to whoever opened the episode.
                self.operator = ep["operator"]
        else:
            self.episode_id = C.open_episode(
                p, cell=self.state.get("cell"), preset=self.state.get("preset"),
                netlist_id=self.state.get("netlist_id"), netlist_text=self.state.get("netlist_text"),
                time_limit=self.state.get("time_limit"), operator=self.operator, task=task,
                tags=["ag-ui"])
            new = True
        self._snap = C.snapshot(p, self.episode_id, self.operator)
        self.emit("STATE_SNAPSHOT", snapshot=self._snap)

        if self.mode == "solve":
            C.solve_once(p, self.episode_id, self.operator, finish=bool(self.props.get("finish", new)),
                         on_event=self.on_agent_event, should_stop=self.stop.is_set)
            if self.stop.is_set() and svc.episode(self.episode_id)["status"] == "open":
                svc.close_with_best(self.episode_id, "stopped by user", self.operator)
        else:
            client = AG.ScriptedLLM(self.props.get("script") or DEFAULT_SCRIPT) if self.mode == "scripted" else None
            agent = C.build_agent(p, operator=self.operator, model=model, client=client,
                                  max_steps=int(self.props.get("max_steps") or 12))
            agent.run(self.episode_id, task, should_stop=self.stop.is_set, close_on_stop=True,
                      on_event=self.on_agent_event)

        final = C.snapshot(p, self.episode_id, self.operator)
        self.emit("STATE_SNAPSHOT", snapshot=final)
        self.emit("RUN_FINISHED", threadId=self.thread_id, runId=self.run_id, result={
            "episode_id": self.episode_id, "outcome": final["status"], "best_objective": final["best_objective"],
            "verified": final["verified"], "checks": final["checks"],
            "files": C.result_files(p, self.episode_id, self.operator)})

    # --------------------------------------------- agent hook -> AG-UI
    def on_agent_event(self, kind: str, data: dict) -> None:
        if kind == "step_started":
            self.emit("STEP_STARTED", stepName=f"turn {data.get('turn')}")
        elif kind == "step_finished":
            self.emit("STEP_FINISHED", stepName=f"turn {data.get('turn')}")
        elif kind == "text":
            mid = f"msg_{uuid.uuid4().hex[:10]}"
            self.emit("TEXT_MESSAGE_START", messageId=mid, role="assistant")
            self.emit("TEXT_MESSAGE_CONTENT", messageId=mid, delta=data["content"])
            self.emit("TEXT_MESSAGE_END", messageId=mid)
        elif kind == "tool_call":
            cid = data["id"]
            self.emit("TOOL_CALL_START", toolCallId=cid, toolCallName=data["name"])
            self.emit("TOOL_CALL_ARGS", toolCallId=cid, delta=data.get("args") or "{}")
            self.emit("TOOL_CALL_END", toolCallId=cid)
        elif kind == "tool_result":
            self.emit("TOOL_CALL_RESULT", messageId=f"tool_{data['id']}", toolCallId=data["id"], role="tool",
                      content=json.dumps(data.get("payload") or {}, ensure_ascii=False, default=str))
            out = data.get("out") or {}
            if out.get("result") or data.get("name") == "finish":
                new = C.snapshot(self.p, self.episode_id, self.operator)
                ops = C.json_patch(self._snap or {}, new)
                if ops:
                    self.emit("STATE_DELTA", delta=ops)
                self._snap = new
        elif kind == "briefing":
            self.emit("CUSTOM", name="briefing", value={
                "shown_entry_ids": data.get("shown_entry_ids") or [],
                "predictor_version": data.get("predictor_version"),
                "turn": data.get("turn"), "ranking": data.get("ranking") or []})
        elif kind == "nudge":
            self.emit("CUSTOM", name="nudge", value={"text": data.get("text", "")})


def encode(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
