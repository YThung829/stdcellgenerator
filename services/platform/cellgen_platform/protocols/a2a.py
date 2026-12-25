"""A2A v0.3 (https://a2a-protocol.org): agent card + JSON-RPC 2.0 tasks.

* ``GET  /.well-known/agent-card.json``  the agent card (server root)
* ``POST /api/platform/a2a``             JSON-RPC: ``message/send``, ``message/stream``,
  ``tasks/get``, ``tasks/cancel``

A message carries either a DataPart ``{skill, cell, preset, netlist_text?, mode?}``
or free text ("route NAND2_X1 on FinFET_4T_SH"). Each layout task runs one
episode through ``ActionService``; its artifacts are a JSON summary (objective,
checks, metrics, episode id), the layout image and the file URLs.

Confidentiality: callers act as operator ``cloud_model`` -- confidential
episodes and netlists are refused (task state ``rejected``) -- unless
``CELLGEN_A2A_TRUSTED=1``, when they act as ``local_model``.

Hand-rolled from the v0.3 specification (the ``a2a-sdk`` on PyPI is now 1.x,
protobuf-based and heavy); shapes follow the spec's JSON names.
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from loguru import logger

from cellgen_platform.platform import PLATFORM_VERSION
from cellgen_platform.protocols import common as C
from cellgen_platform.service import ServiceError

PROTOCOL_VERSION = "0.3.0"
TERMINAL = {"completed", "failed", "canceled", "rejected"}
SKILLS = ("layout-cell", "ask-knowledge", "flywheel-status")

# JSON-RPC / A2A error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
TASK_NOT_FOUND, TASK_NOT_CANCELABLE, PUSH_NOT_SUPPORTED, UNSUPPORTED = -32001, -32002, -32003, -32004


class RpcError(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def trusted(p) -> bool:
    return bool(getattr(p.settings, "a2a_trusted", False))


def operator(p) -> str:
    return "local_model" if trusted(p) else "cloud_model"


# ------------------------------------------------------------------ card
def agent_card(p) -> dict:
    url = getattr(p.settings, "a2a_url", "http://localhost:8000/api/platform/a2a")
    presets = p.presets()
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": "cellgen-platform",
        "description": "標準元件自動佈局平台：給 netlist 或 cell 加製程，回傳版面、檢查結果（求解器、結構、邏輯 LVS）與檔案。"
                       " Standard-cell place-and-route platform: give a netlist or a cell plus a process, get back"
                       " a verified layout, its checks and its files. Every run is recorded as training data.",
        "url": url,
        "preferredTransport": "JSONRPC",
        "additionalInterfaces": [{"url": url, "transport": "JSONRPC"}],
        "provider": {"organization": "STDcellgenerator", "url": url.split("/api/")[0]},
        "version": PLATFORM_VERSION,
        "documentationUrl": url.split("/api/")[0] + "/docs",
        "capabilities": {"streaming": True, "pushNotifications": False, "stateTransitionHistory": False},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["application/json", "text/plain", "image/png"],
        "supportsAuthenticatedExtendedCard": False,
        "skills": [
            {"id": "layout-cell", "name": "排一顆 cell（layout a cell）",
             "description": "netlist 或 cell + 製程 → 版面、三項檢查、檔案。Netlist or cell + process (preset) -> layout,"
                            " checks (solver, structure, logical LVS), files. DataPart: {skill: 'layout-cell', cell,"
                            " preset, netlist_text?, mode?: 'solve'|'agent', time_limit?}.",
             "tags": ["layout", "place-and-route", "standard-cell", "eda"],
             "examples": ["route NAND2_X1 on FinFET_4T_SH",
                          '{"skill": "layout-cell", "cell": "INV_X1", "preset": "FinFET_4T_SH", "mode": "solve"}'],
             "inputModes": ["text/plain", "application/json"],
             "outputModes": ["application/json", "image/png"]},
            {"id": "ask-knowledge", "name": "查知識庫（ask the knowledge base）",
             "description": "搜尋規則、playbook 條目、wiki 與相似案例。Search rules, playbook entries, wiki pages and"
                            " similar cases. DataPart: {skill: 'ask-knowledge', query}.",
             "tags": ["knowledge", "playbook", "search"],
             "examples": ["how do dummy slots help an infeasible cell?",
                          '{"skill": "ask-knowledge", "query": "via cost"}'],
             "inputModes": ["text/plain", "application/json"], "outputModes": ["application/json"]},
            {"id": "flywheel-status", "name": "飛輪狀態（flywheel status）",
             "description": "資料飛輪每個流的計數、最後執行與晉升決定。Counts, last runs and gate decisions of every"
                            " data-flywheel flow.",
             "tags": ["status", "flywheel", "ops"],
             "examples": ["flywheel status", '{"skill": "flywheel-status"}'],
             "inputModes": ["text/plain", "application/json"], "outputModes": ["application/json"]},
        ],
        "metadata": {"presets": presets, "trusted": trusted(p)},
    }


# ------------------------------------------------------------------ tasks
@dataclass
class Task:
    id: str
    context_id: str
    request: dict
    state: str = "submitted"
    status_message: dict | None = None
    timestamp: str = field(default_factory=_now)
    history: list = field(default_factory=list)
    artifacts: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    done: threading.Event = field(default_factory=threading.Event)
    stop: threading.Event = field(default_factory=threading.Event)
    subscribers: list = field(default_factory=list)

    def view(self, history_length: int | None = None) -> dict:
        status = {"state": self.state, "timestamp": self.timestamp}
        if self.status_message:
            status["message"] = self.status_message
        hist = self.history if history_length is None else self.history[-history_length:] if history_length else []
        return {"kind": "task", "id": self.id, "contextId": self.context_id, "status": status,
                "history": list(hist), "artifacts": list(self.artifacts), "metadata": dict(self.metadata)}


class TaskStore:
    def __init__(self):
        self.tasks: dict[str, Task] = {}
        self.lock = threading.Lock()

    def get(self, task_id: str) -> Task:
        with self.lock:
            t = self.tasks.get(task_id)
        if t is None:
            raise RpcError(TASK_NOT_FOUND, f"Task not found: {task_id}")
        return t

    def add(self, t: Task) -> None:
        with self.lock:
            self.tasks[t.id] = t

    # ---- updates (published to stream subscribers)
    def _publish(self, t: Task, event: dict) -> None:
        for q in list(t.subscribers):
            q.put(event)

    def set_state(self, t: Task, state: str, text: str | None = None, data: dict | None = None) -> None:
        with self.lock:
            if t.state in TERMINAL:
                return                  # a canceled task stays canceled
            t.state, t.timestamp = state, _now()
            t.status_message = agent_message(t, text, data) if (text or data) else None
            if t.status_message:
                t.history.append(t.status_message)
        final = state in TERMINAL
        self._publish(t, {"kind": "status-update", "taskId": t.id, "contextId": t.context_id,
                          "status": {"state": t.state, "timestamp": t.timestamp,
                                     **({"message": t.status_message} if t.status_message else {})},
                          "final": final})
        if final:
            t.done.set()
            for q in list(t.subscribers):
                q.put(None)

    def add_artifact(self, t: Task, artifact: dict) -> None:
        with self.lock:
            t.artifacts.append(artifact)
        self._publish(t, {"kind": "artifact-update", "taskId": t.id, "contextId": t.context_id,
                          "artifact": artifact, "append": False, "lastChunk": True})


def store(p) -> TaskStore:
    s = getattr(p, "_a2a_tasks", None)
    if s is None:
        s = p._a2a_tasks = TaskStore()
    return s


def agent_message(t: Task, text: str | None, data: dict | None = None) -> dict:
    parts = []
    if text:
        parts.append({"kind": "text", "text": text})
    if data:
        parts.append({"kind": "data", "data": data})
    return {"kind": "message", "role": "agent", "messageId": f"msg_{uuid.uuid4().hex[:10]}", "parts": parts,
            "taskId": t.id, "contextId": t.context_id}


# ------------------------------------------------------------ parsing
def parse_request(p, message: dict) -> dict:
    """The DataPart (if any) merged over what the free text says."""
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        raise RpcError(INVALID_PARAMS, "message.parts must be a non-empty list")
    data: dict = {}
    texts = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        kind = part.get("kind") or part.get("type")
        if kind == "data" and isinstance(part.get("data"), dict):
            data.update(part["data"])
        elif kind == "text" and part.get("text"):
            texts.append(str(part["text"]))
    text = "\n".join(texts)
    req = C.parse_text_request(p, text) if text else {}
    req.update({k: v for k, v in data.items() if v is not None})
    if "skill" not in req:
        req["skill"] = "layout-cell" if req.get("cell") or req.get("netlist_text") else "ask-knowledge"
    if req["skill"] not in SKILLS:
        raise RpcError(INVALID_PARAMS, f"unknown skill {req['skill']!r}; one of {list(SKILLS)}")
    req["text"] = text
    return req


# ------------------------------------------------------------ handling
def handle(p, body, base_url: str = "") -> dict | tuple[str, object]:
    """One JSON-RPC request -> a response dict, or ("stream", iterator of response dicts)."""
    rid = body.get("id") if isinstance(body, dict) else None
    try:
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
            raise RpcError(INVALID_REQUEST, "Invalid JSON-RPC request")
        params = body.get("params") or {}
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        method = body["method"]
        if method == "message/send":
            return _ok(rid, send(p, params, base_url))
        if method == "message/stream":
            return "stream", stream(p, params, base_url, rid)
        if method == "tasks/get":
            t = store(p).get(_task_id(params))
            return _ok(rid, t.view(params.get("historyLength")))
        if method == "tasks/cancel":
            return _ok(rid, cancel(p, _task_id(params)))
        if method in ("tasks/resubscribe",):
            return "stream", resubscribe(p, _task_id(params), rid)
        if method.startswith("tasks/pushNotificationConfig/"):
            raise RpcError(PUSH_NOT_SUPPORTED, "Push Notification is not supported")
        raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
    except RpcError as exc:
        return _err(rid, exc.code, exc.message, exc.data)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("A2A request failed")
        return _err(rid, INTERNAL, f"Internal error: {exc}")


def _task_id(params: dict) -> str:
    tid = params.get("id")
    if not isinstance(tid, str) or not tid:
        raise RpcError(INVALID_PARAMS, "params.id (task id) is required")
    return tid


def _ok(rid, result) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _err(rid, code: int, message: str, data=None) -> dict:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": err}


def _new_task(p, params: dict, base_url: str) -> tuple[Task, queue.Queue | None]:
    message = params.get("message")
    if not isinstance(message, dict):
        raise RpcError(INVALID_PARAMS, "params.message is required")
    req = parse_request(p, message)
    t = Task(id=f"task_{uuid.uuid4().hex[:12]}", context_id=message.get("contextId") or f"ctx_{uuid.uuid4().hex[:8]}",
             request=req, metadata={"skill": req["skill"], "operator": operator(p)})
    user_msg = {**message, "kind": "message", "taskId": t.id, "contextId": t.context_id}
    user_msg.setdefault("messageId", f"msg_{uuid.uuid4().hex[:10]}")
    t.history.append(user_msg)
    return t, base_url


def _start(p, t: Task, base_url: str) -> None:
    store(p).add(t)
    threading.Thread(target=_work, args=(p, t, base_url), daemon=True, name=f"a2a-{t.id}").start()


def send(p, params: dict, base_url: str) -> dict:
    t, base_url = _new_task(p, params, base_url)
    _start(p, t, base_url)
    cfg = params.get("configuration") or {}
    if cfg.get("blocking", True):
        t.done.wait(float(getattr(p.settings, "a2a_block_timeout", 600)))
    return t.view(cfg.get("historyLength"))


def stream(p, params: dict, base_url: str, rid):
    t, base_url = _new_task(p, params, base_url)
    q: queue.Queue = queue.Queue()
    t.subscribers.append(q)
    first = t.view()
    _start(p, t, base_url)
    return _drain(t, q, rid, first)


def resubscribe(p, task_id: str, rid):
    t = store(p).get(task_id)
    q: queue.Queue = queue.Queue()
    t.subscribers.append(q)
    first = t.view()
    if t.state in TERMINAL:
        q.put(None)
    return _drain(t, q, rid, first)


def _drain(t: Task, q: queue.Queue, rid, first: dict):
    def gen(stop_flag=lambda: False):
        try:
            yield _ok(rid, first)
            while True:
                try:
                    ev = q.get(timeout=0.25)
                except queue.Empty:
                    if stop_flag():
                        return
                    continue
                if ev is None:
                    return
                yield _ok(rid, ev)
        finally:
            if q in t.subscribers:
                t.subscribers.remove(q)
    return gen


def cancel(p, task_id: str) -> dict:
    s = store(p)
    t = s.get(task_id)
    if t.state in TERMINAL:
        raise RpcError(TASK_NOT_CANCELABLE, f"Task cannot be canceled: it is {t.state}")
    t.stop.set()
    s.set_state(t, "canceled", "已取消（canceled by the caller）")
    return t.view()


# ------------------------------------------------------------- the work
def _work(p, t: Task, base_url: str) -> None:
    s = store(p)
    s.set_state(t, "working", "開始處理（working）")
    try:
        skill = t.request["skill"]
        if skill == "layout-cell":
            _layout(p, t, base_url)
        elif skill == "ask-knowledge":
            _ask(p, t)
        else:
            _status(p, t)
    except ServiceError as exc:
        s.set_state(t, "rejected" if exc.status == 403 else "failed", str(exc))
    except Exception as exc:
        logger.exception(f"A2A task {t.id} failed")
        s.set_state(t, "failed", f"{type(exc).__name__}: {exc}")
    finally:
        t.done.set()


def _layout(p, t: Task, base_url: str) -> None:
    s, svc, req = store(p), p.service, t.request
    op = operator(p)
    mode = req.get("mode") or "solve"
    if mode not in ("solve", "agent"):
        raise ServiceError(f"mode 只能是 solve 或 agent（got {mode!r}）")
    if req.get("episode_id"):
        eid = req["episode_id"]
        ep = svc.episode(eid, operator=op)
        if ep["status"] != "open":
            raise ServiceError(f"這個 episode 已經結束（{ep['status']}）", 409)
    else:
        eid = C.open_episode(p, cell=req.get("cell"), preset=req.get("preset"), netlist_id=req.get("netlist_id"),
                             netlist_text=req.get("netlist_text"), time_limit=req.get("time_limit"), operator=op,
                             task=req.get("text") or f"A2A layout-cell {req.get('cell')}", tags=["a2a"])
    t.metadata["episode_id"] = eid
    s.set_state(t, "working", f"已開 episode {eid}，求解中（solving）", {"episode_id": eid})
    if mode == "solve":
        C.solve_once(p, eid, op, finish=True, should_stop=t.stop.is_set)
    else:
        agent = C.build_agent(p, operator=op, model=req.get("model"), max_steps=int(req.get("max_steps") or 12))
        agent.run(eid, req.get("text") or f"Find a verified layout for {req.get('cell')}",
                  should_stop=t.stop.is_set, close_on_stop=True)
    if t.stop.is_set():
        if svc.episode(eid)["status"] == "open":
            svc.close_with_best(eid, "canceled by the A2A caller", op)
        return
    snap = C.snapshot(p, eid, op)
    files = C.result_files(p, eid, op, with_paths=trusted(p))
    for f in files:
        f["url"] = base_url + f["url"]
    summary = {"episode_id": eid, "cell": snap["cell"], "preset": snap["preset"], "status": snap["status"],
               "verified": snap["verified"], "objective": snap["best_objective"], "checks": snap["checks"],
               "metrics": snap["metrics"], "steps": snap["steps"]}
    s.add_artifact(t, {"artifactId": f"{t.id}-summary", "name": "summary",
                       "description": "目標值、三項檢查與指標（objective, checks, metrics）",
                       "parts": [{"kind": "data", "data": summary}], "metadata": {"episode_id": eid}})
    if snap["layout_image_url"]:
        s.add_artifact(t, {"artifactId": f"{t.id}-image", "name": "layout-image", "description": "版面圖",
                           "parts": [{"kind": "file", "file": {"uri": base_url + snap["layout_image_url"],
                                                               "mimeType": "image/png",
                                                               "name": f"{eid}.png"}}]})
    s.add_artifact(t, {"artifactId": f"{t.id}-files", "name": "files", "description": "結果檔案的下載網址",
                       "parts": [{"kind": "data", "data": {"episode_id": eid, "files": files,
                                                           "layout_image_url": base_url + snap["layout_image_url"]
                                                           if snap["layout_image_url"] else None}}]})
    verdict = "通過驗證" if snap["verified"] else "沒有通過驗證"
    s.set_state(t, "completed", f"{snap['cell']} 完成：{verdict}，目標值 {snap['best_objective']}"
                                f"（episode {eid}）", {"episode_id": eid, "verified": snap["verified"]})


def _confidential_ids(p) -> set[str]:
    return {r["id"] for r in p.db.query("SELECT id FROM episodes WHERE confidential=1")}


def _ask(p, t: Task) -> None:
    s, req = store(p), t.request
    op = operator(p)
    q = req.get("query") or req.get("text") or ""
    if not q.strip():
        raise ServiceError("請給一個問題（query）")
    st = None
    if req.get("episode_id"):
        st = p.service.state(req["episode_id"], operator=op)
    res = p.knowledge.query(q, int(req.get("limit") or 6), st)
    if op == "cloud_model":
        res = C.scrub(res, _confidential_ids(p))
    s.add_artifact(t, {"artifactId": f"{t.id}-answer", "name": "knowledge",
                       "parts": [{"kind": "data", "data": res}]})
    n = len(res.get("hits") or [])
    s.set_state(t, "completed", f"找到 {n} 筆相關知識")


def _status(p, t: Task) -> None:
    s = store(p)
    wheel = getattr(p, "flywheel", None)
    if wheel is not None and hasattr(wheel, "status"):
        data = wheel.status()
    else:
        data = {"flows": [], "note": "飛輪尚未載入（flywheel not loaded）"}
    counts = p.db.query("SELECT status, COUNT(*) AS n FROM episodes GROUP BY status")
    data = {**data, "episodes": {r["status"]: r["n"] for r in counts}, "generated_at": time.time()}
    if operator(p) == "cloud_model":
        data = C.scrub(data, _confidential_ids(p))
    s.add_artifact(t, {"artifactId": f"{t.id}-status", "name": "flywheel-status",
                       "parts": [{"kind": "data", "data": json.loads(json.dumps(data, default=str))}]})
    s.set_state(t, "completed", "飛輪狀態")
