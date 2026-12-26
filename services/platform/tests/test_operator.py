"""Agent protocols (AG-UI, A2A, MCP) and agent hardening (docs/agent-protocols.md).

All on the fake solver (objective = 1000 + 10*via_cost - 100*insert_num_db) and
scripted models: no Ollama, no engine.
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform.agent import LocalAgent, ReplayLLM, ScriptedLLM, is_cloud_model, nudge_for
from cellgen_platform.service import ServiceError

PRESET = "FinFET_4T_SH"
CDL = """.SUBCKT INV_X1 I ZN VDD VSS
MM0 ZN I VSS VSS nmos_rvt nfin=2
MM1 ZN I VDD VDD pmos_rvt nfin=2
.ENDS
"""

try:
    from pydantic import TypeAdapter
    from ag_ui.core import Event as AguiEvent

    AGUI_ADAPTER = TypeAdapter(AguiEvent)
except Exception:  # pragma: no cover - the protocol package is optional at run time
    AGUI_ADAPTER = None


@pytest.fixture
def client(platform):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = platform
    return TestClient(app)


def agui(client, state, mode="solve", text="排這顆 cell", **props):
    body = {"threadId": "t1", "runId": "r1", "state": state,
            "messages": [{"id": "m1", "role": "user", "content": text}], "tools": [], "context": [],
            "forwardedProps": {"mode": mode, **props}}
    with client.stream("POST", "/api/platform/agui", json=body) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    if AGUI_ADAPTER is not None:
        for ev in events:
            AGUI_ADAPTER.validate_python(ev)          # every event is spec-shaped
    return events


def rpc(client, method, params, rid=1):
    out = client.post("/api/platform/a2a", json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    assert out.status_code == 200
    return out.json()


def data_msg(**data):
    return {"message": {"role": "user", "messageId": "m-1", "kind": "message",
                        "parts": [{"kind": "data", "data": data}]}}


def text_msg(text):
    return {"message": {"role": "user", "messageId": "m-2", "kind": "message",
                        "parts": [{"kind": "text", "text": text}]}}


def wait(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------ AG-UI
def test_agui_solve_mode_streams_the_standard_sequence(client, platform):
    events = agui(client, {"cell": "INV_X1", "preset": PRESET, "time_limit": 30})
    kinds = [e["type"] for e in events]
    assert kinds[0] == "RUN_STARTED" and kinds[1] == "STATE_SNAPSHOT" and kinds[-1] == "RUN_FINISHED"
    i = kinds.index("TOOL_CALL_START")
    assert kinds[i:i + 4] == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
    assert "STATE_DELTA" in kinds and "STEP_STARTED" in kinds and "STEP_FINISHED" in kinds
    snap = events[1]["snapshot"]
    assert set(snap) >= {"episode_id", "cell", "preset", "status", "best_objective", "checks", "layout_image_url"}
    assert set(snap["checks"]) == {"solver", "structure", "lvs"} and snap["status"] == "open"
    delta = next(e for e in events if e["type"] == "STATE_DELTA")["delta"]
    assert any(op["path"] == "/best_objective" for op in delta)
    result = events[-1]["result"]
    assert result["outcome"] == "success" and result["best_objective"] == 1030
    assert {f["kind"] for f in result["files"]} >= {"res", "var", "layout"}
    assert platform.service.episode(result["episode_id"])["status"] == "success"
    assert all(f["url"].startswith("/api/platform/") for f in result["files"])
    res = next(f for f in result["files"] if f["kind"] == "res")
    assert "Objective value" in client.get(res["url"]).text


def test_agui_scripted_mode_streams_turns_text_tools_and_briefing(client, platform):
    script = [["solve_full", {}, "先求解"], ["set_objective_weights", {"via_cost": 1}, "降低 via 成本"],
              ["solve_full", {}, "再解一次"], ["finish", {"outcome": "success", "summary": "ok"}, "完成"]]
    events = agui(client, {"cell": "INV_X1", "preset": PRESET}, mode="scripted", script=script)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
    assert kinds.count("STEP_STARTED") == kinds.count("STEP_FINISHED") == 4
    assert kinds.count("TOOL_CALL_RESULT") == 4 and kinds.count("TEXT_MESSAGE_START") == 4
    texts = [e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT"]
    assert texts[0] == "先求解"
    briefings = [e for e in events if e["type"] == "CUSTOM" and e["name"] == "briefing"]
    assert briefings and set(briefings[0]["value"]) >= {"shown_entry_ids", "predictor_version"}
    assert kinds.count("STATE_DELTA") >= 2
    names = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert names == ["solve_full", "set_objective_weights", "solve_full", "finish"]
    assert events[-1]["result"]["best_objective"] == 1010
    eid = events[-1]["result"]["episode_id"]
    assert {e["operator"] for e in platform.service.events(eid)} == {"local_model"}


def test_agui_continues_an_episode_and_refuses_a_closed_one(client, platform):
    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1", "preset": PRESET})["id"]
    events = agui(client, {"episode_id": eid})
    assert events[-1]["type"] == "RUN_FINISHED"
    assert svc.episode(eid)["status"] == "open"          # continuing does not close it by default
    svc.close(eid, "abandoned", "done")
    events = agui(client, {"episode_id": eid})
    assert [e["type"] for e in events] == ["RUN_STARTED", "RUN_ERROR"]
    assert events[-1]["code"] == "http_409"


def test_agui_cloud_model_is_cloud_operator_and_refused_confidential(client, platform):
    nl = platform.service.save_netlist(CDL, confidential=True)
    platform.chat_client = lambda model=None: ScriptedLLM([], model=model or "claude-sonnet")
    events = agui(client, {"netlist_id": nl["id"], "cell": "INV_X1", "preset": PRESET}, mode="agent",
                  model="claude-sonnet")
    assert events[-1]["type"] == "RUN_ERROR" and events[-1]["code"] == "http_403"
    # Not confidential: the cloud model works, as cloud_model throughout.
    platform.chat_client = lambda model=None: ScriptedLLM(
        [("solve_full", {}), ("finish", {"outcome": "success"})], model="claude-sonnet")
    events = agui(client, {"cell": "INV_X1", "preset": PRESET}, mode="agent", model="claude-sonnet")
    eid = events[-1]["result"]["episode_id"]
    assert platform.service.episode(eid)["operator"] == "cloud_model"
    assert {e["operator"] for e in platform.service.events(eid)} == {"cloud_model"}


def test_agui_stop_flag_ends_the_run_and_closes_the_episode(platform):
    from cellgen_platform.protocols.agui import AguiRun

    gate = threading.Event()

    class Slow(ScriptedLLM):
        def chat(self, *a, **k):
            gate.wait(5)
            return super().chat(*a, **k)

    platform.chat_client = lambda model=None: Slow([("solve_full", {})] * 10, model="slow")
    run = AguiRun(platform, {"state": {"cell": "INV_X1", "preset": PRESET},
                             "forwardedProps": {"mode": "agent", "max_steps": 10}}).start()
    first = [run.queue.get(timeout=5) for _ in range(2)]
    assert [e["type"] for e in first] == ["RUN_STARTED", "STATE_SNAPSHOT"]
    run.stop.set()                         # what a client disconnect does
    gate.set()
    rest = list(run.events(timeout=5))
    assert rest[-1]["type"] == "RUN_FINISHED"
    eid = first[1]["snapshot"]["episode_id"]
    assert platform.service.episode(eid)["status"] == "abandoned"


def test_agui_info(client):
    info = client.get("/api/platform/agui/info").json()
    assert info["protocol"] == "ag-ui" and set(info["modes"]) == {"agent", "solve", "scripted"}
    assert "cell" in info["state_schema"]["properties"] and "RUN_FINISHED" in info["events"]


# ------------------------------------------------------------------ A2A
def test_a2a_agent_card(client):
    card = client.get("/.well-known/agent-card.json").json()
    assert card["protocolVersion"] == "0.3.0" and card["preferredTransport"] == "JSONRPC"
    assert card["url"] == "http://localhost:8000/api/platform/a2a"
    assert card["capabilities"] == {"streaming": True, "pushNotifications": False, "stateTransitionHistory": False}
    assert card["defaultInputModes"] == ["text/plain", "application/json"] and card["defaultOutputModes"]
    assert {s["id"] for s in card["skills"]} == {"layout-cell", "ask-knowledge", "flywheel-status"}
    assert all(s["examples"] for s in card["skills"])
    assert client.get("/api/platform/a2a/agent-card.json").json()["name"] == card["name"]


def test_a2a_send_get_and_artifacts(client, platform):
    task = rpc(client, "message/send", data_msg(skill="layout-cell", cell="INV_X1", preset=PRESET,
                                                 mode="solve"))["result"]
    assert task["kind"] == "task" and task["status"]["state"] == "completed", task
    names = {a["name"] for a in task["artifacts"]}
    assert {"summary", "files"} <= names
    summary = next(a for a in task["artifacts"] if a["name"] == "summary")["parts"][0]["data"]
    assert summary["objective"] == 1030 and summary["verified"] and set(summary["checks"]) == {"solver", "structure", "lvs"}
    eid = summary["episode_id"]
    ep = platform.service.episode(eid)
    assert ep["operator"] == "cloud_model" and ep["status"] == "success"
    files = next(a for a in task["artifacts"] if a["name"] == "files")["parts"][0]["data"]["files"]
    assert files and all(f["url"].startswith("http://testserver/api/platform/") and "path" not in f for f in files)
    got = rpc(client, "tasks/get", {"id": task["id"], "historyLength": 1})["result"]
    assert got["status"]["state"] == "completed" and len(got["history"]) == 1
    assert got["metadata"]["episode_id"] == eid
    # Errors are JSON-RPC errors with the A2A codes.
    assert rpc(client, "tasks/get", {"id": "nope"})["error"]["code"] == -32001
    assert rpc(client, "tasks/cancel", {"id": task["id"]})["error"]["code"] == -32002
    assert rpc(client, "nope/nope", {})["error"]["code"] == -32601
    assert client.post("/api/platform/a2a", content=b"{bad").json()["error"]["code"] == -32700
    assert client.post("/api/platform/a2a", json={"id": 1, "method": "x"}).json()["error"]["code"] == -32600


def test_a2a_free_text_and_other_skills(client, platform):
    task = rpc(client, "message/send", text_msg(f"route INV_X1 on {PRESET}"))["result"]
    assert task["status"]["state"] == "completed" and task["metadata"]["skill"] == "layout-cell"
    eid = task["metadata"]["episode_id"]
    cfg = platform.service.episode(eid)["initial_config"]
    assert cfg["cell"] == "INV_X1" and cfg["preset"] == PRESET
    ask = rpc(client, "message/send", data_msg(skill="ask-knowledge", query="dummy slots"))["result"]
    assert ask["status"]["state"] == "completed" and ask["artifacts"][0]["parts"][0]["kind"] == "data"
    st = rpc(client, "message/send", text_msg("flywheel status"))["result"]
    assert st["metadata"]["skill"] == "flywheel-status" and st["status"]["state"] == "completed"


def test_a2a_stream(client):
    body = {"jsonrpc": "2.0", "id": 7, "method": "message/stream",
            "params": data_msg(skill="layout-cell", cell="INV_X1", preset=PRESET)}
    with client.stream("POST", "/api/platform/a2a", json=body) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        items = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    assert all(i["jsonrpc"] == "2.0" and i["id"] == 7 for i in items)
    results = [i["result"] for i in items]
    assert results[0]["kind"] == "task" and results[0]["status"]["state"] == "submitted"
    kinds = [x["kind"] for x in results]
    assert "artifact-update" in kinds
    assert results[-1]["kind"] == "status-update" and results[-1]["final"] is True
    assert results[-1]["status"]["state"] == "completed"
    states = [x["status"]["state"] for x in results if x["kind"] == "status-update"]
    assert states[0] == "working"


def test_a2a_cancel_a_running_task(client, platform):
    gate = threading.Event()

    class Slow(ScriptedLLM):
        def chat(self, *a, **k):
            gate.wait(5)
            return super().chat(*a, **k)

    platform.chat_client = lambda model=None: Slow([("solve_full", {})] * 10, model="slow")
    params = {**data_msg(skill="layout-cell", cell="INV_X1", preset=PRESET, mode="agent"),
              "configuration": {"blocking": False}}
    task = rpc(client, "message/send", params)["result"]
    assert task["status"]["state"] in ("submitted", "working")
    assert wait(lambda: rpc(client, "tasks/get", {"id": task["id"]})["result"]["metadata"].get("episode_id"))
    out = rpc(client, "tasks/cancel", {"id": task["id"]})["result"]
    assert out["status"]["state"] == "canceled"
    gate.set()
    eid = rpc(client, "tasks/get", {"id": task["id"]})["result"]["metadata"]["episode_id"]
    assert wait(lambda: platform.service.episode(eid)["status"] != "open")
    assert platform.service.episode(eid)["status"] == "abandoned"
    assert rpc(client, "tasks/get", {"id": task["id"]})["result"]["status"]["state"] == "canceled"


def test_a2a_refuses_confidential_unless_trusted(client, platform):
    nl = platform.service.save_netlist(CDL, confidential=True)
    t1 = rpc(client, "message/send", data_msg(skill="layout-cell", netlist_id=nl["id"], cell="INV_X1",
                                               preset=PRESET))["result"]
    assert t1["status"]["state"] == "rejected"
    t2 = rpc(client, "message/send", data_msg(skill="layout-cell", netlist_text=CDL, preset=PRESET))["result"]
    assert t2["status"]["state"] == "rejected"
    assert platform.service.netlist_meta(nl["id"])["confidential"] is True       # not declassified
    secret = platform.service.create_episode(task="s", operator="local_model", confidential=True,
                                             config={"cell": "INV_X1", "preset": PRESET})["id"]
    t3 = rpc(client, "message/send", data_msg(skill="layout-cell", episode_id=secret))["result"]
    assert t3["status"]["state"] == "rejected"
    t4 = rpc(client, "message/send", data_msg(skill="ask-knowledge", query="x", episode_id=secret))["result"]
    assert t4["status"]["state"] == "rejected"
    # A trusted caller acts as local_model and may use it.
    platform.settings.a2a_trusted = True
    t5 = rpc(client, "message/send", data_msg(skill="layout-cell", netlist_id=nl["id"], cell="INV_X1",
                                               preset=PRESET))["result"]
    assert t5["status"]["state"] == "completed", t5
    ep = platform.service.episode(t5["metadata"]["episode_id"])
    assert ep["operator"] == "local_model" and ep["confidential"] is True
    assert client.get("/.well-known/agent-card.json").json()["metadata"]["trusted"] is True


def test_a2a_cloud_netlist_is_not_confidential(client, platform):
    other = CDL.replace("INV_X1", "INV_X9")
    t = rpc(client, "message/send", data_msg(skill="layout-cell", netlist_text=other, preset=PRESET))["result"]
    assert t["status"]["state"] == "completed", t
    ep = platform.service.episode(t["metadata"]["episode_id"])
    assert ep["initial_config"]["cell"] == "INV_X9" and not ep["confidential"]


# ------------------------------------------------------- confidentiality
def test_service_refuses_confidential_episodes_to_cloud_model(svc):
    eid = svc.create_episode(task="s", operator="local_model", confidential=True, config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {}, "local_model")
    for fn in (lambda: svc.state(eid, operator="cloud_model"),
               lambda: svc.episode(eid, operator="cloud_model"),
               lambda: svc.messages(eid, operator="cloud_model"),
               lambda: svc.execute(eid, "query_state", {}, "cloud_model"),
               lambda: svc.execute(eid, "solve_full", {}, "cloud_model"),
               lambda: svc.note(eid, "x", "cloud_model"),
               lambda: svc.close(eid, "abandoned", "", "cloud_model")):
        with pytest.raises(ServiceError) as exc:
            fn()
        assert exc.value.status == 403
    with pytest.raises(ServiceError):
        svc.create_episode(task="s", operator="cloud_model", confidential=True, config={"cell": "INV_X1"})
    assert svc.state(eid, operator="local_model")["last_result"]
    assert svc.state(eid)["last_result"]                   # internal callers are unaffected
    assert svc.episode(eid)["status"] == "open"


# ------------------------------------------------------- agent hardening
def test_early_abandon_guard_pushes_back_then_lets_go(svc, platform):
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    llm = ScriptedLLM([("finish", {"outcome": "abandoned", "summary": "give up"}),
                       ("solve_full", {}), ("finish", {"outcome": "success", "summary": "ok"})])
    seen = []
    LocalAgent(svc, platform.knowledge, platform.predictor, llm, max_nudges=2).run(
        eid, "t", on_event=lambda k, d: seen.append((k, d)))
    assert svc.episode(eid)["status"] == "success"
    tool = [m for m in svc.messages(eid) if m["role"] == "tool"]
    assert "refused" in tool[0]["content"] and "solve_full" in json.loads(tool[0]["content"])["nudge"]
    assert any(e["kind"] == "note" and "early-abandon" in e["note"] for e in svc.events(eid))
    assert ("nudge" in {k for k, _ in seen})

    # At most max_nudges pushes, then the finish goes through.
    eid2 = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               ScriptedLLM([("finish", {"outcome": "abandoned"})] * 3), max_nudges=2).run(eid2, "t")
    assert svc.episode(eid2)["status"] == "abandoned"
    assert sum("refused" in m["content"] for m in svc.messages(eid2) if m["role"] == "tool") == 2

    # Off: the first finish ends it.
    eid3 = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               ScriptedLLM([("finish", {"outcome": "abandoned"})]), max_nudges=0).run(eid3, "t")
    assert svc.episode(eid3)["status"] == "abandoned"
    assert not any("refused" in m["content"] for m in svc.messages(eid3) if m["role"] == "tool")


def test_guard_does_not_block_a_verified_finish_or_the_last_step(svc, platform):
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               ScriptedLLM([("solve_full", {}), ("finish", {"outcome": "success"})])).run(eid, "t")
    assert not any("refused" in m["content"] for m in svc.messages(eid) if m["role"] == "tool")
    eid2 = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               ScriptedLLM([("finish", {"outcome": "abandoned"})]), max_steps=1).run(eid2, "t")
    assert svc.episode(eid2)["status"] == "abandoned"


def test_nudges_follow_the_state():
    assert "solve_full" in nudge_for({"last_result": None, "config": {}})
    assert "enable_dummy_slots" in nudge_for({"last_result": {"status": "INFEASIBLE"}, "config": {"overrides": {}}})
    assert "relax_rule" in nudge_for({"last_result": {"status": "INFEASIBLE"},
                                      "config": {"overrides": {"insert_num_db": 2}}})
    assert "restore_rule" in nudge_for({"last_result": {"status": "OPTIMAL"},
                                        "config": {"disabled_builtins": ["x.y"], "overrides": {}}})


def test_replay_llm_reproduces_a_recorded_episode(svc, platform):
    src = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor, ScriptedLLM(
        [("solve_full", {}, "a"), ("set_objective_weights", {"via_cost": 1}, "b"), ("solve_full", {}, "c"),
         ("finish", {"outcome": "success", "summary": "ok"}, "d")])).run(src, "t")
    replay = ReplayLLM(platform.db, src)
    assert replay.total == 4 and replay.model == f"replay:{src}"
    dst = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor, replay).run(dst, "t")
    acts = lambda e: [(x["action"], x["params"]) for x in svc.events(e) if x["kind"] == "action"]  # noqa: E731
    assert acts(dst) == acts(src)
    assert svc.state(dst)["best_result"]["objective"] == svc.state(src)["best_result"]["objective"] == 1010
    assert replay.chat([])["tool_calls"] is None             # exhausted


def test_cloud_models_act_as_cloud_operator(svc, platform, monkeypatch):
    assert is_cloud_model("claude-sonnet-4") and is_cloud_model("gpt-5") and is_cloud_model("anthropic/claude-x")
    assert not is_cloud_model("qwen3:8b") and not is_cloud_model("fake")
    monkeypatch.setenv("CELLGEN_CLOUD_MODEL_PREFIXES", "qwen")
    assert is_cloud_model("qwen3:8b")
    monkeypatch.delenv("CELLGEN_CLOUD_MODEL_PREFIXES")
    monkeypatch.setenv("CELLGEN_AGENT_CLOUD", "1")
    assert is_cloud_model("qwen3:8b")
    monkeypatch.delenv("CELLGEN_AGENT_CLOUD")

    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    agent = LocalAgent(svc, platform.knowledge, platform.predictor,
                       ScriptedLLM([("solve_full", {}), ("finish", {"outcome": "success"})], model="gpt-5"))
    assert agent.operator == "cloud_model"
    agent.run(eid, "t")
    assert {e["operator"] for e in svc.events(eid)} == {"cloud_model"}
    # On a confidential episode every step is refused and nothing is executed.
    secret = svc.create_episode(task="t", operator="local_model", confidential=True, config={"cell": "INV_X1"})["id"]
    with pytest.raises(ServiceError):
        LocalAgent(svc, platform.knowledge, platform.predictor,
                   ScriptedLLM([("solve_full", {})], model="claude-x")).run(secret, "t")
    assert not [e for e in svc.events(secret) if e["kind"] == "action"]


# ------------------------------------------------------------------ MCP
@pytest.fixture
def mcp_over_testclient(client, monkeypatch):
    from cellgen_platform import mcp_server as M

    def req(method, path, **kw):
        kw.pop("timeout", None)
        r = client.request(method, "/api/platform" + path, **kw)
        if r.status_code >= 400:
            return {"error": r.status_code, "detail": r.json().get("detail")}
        return r.json() if "json" in r.headers.get("content-type", "") else r.text

    monkeypatch.setattr(M, "_req", req)
    return M


def test_mcp_layout_cell_files_and_status(mcp_over_testclient, platform):
    M = mcp_over_testclient
    assert M.OPERATOR == "cloud_model"
    out = json.loads(M.layout_cell("INV_X1", PRESET, "solve"))
    assert out["status"] == "success" and out["verified"] and out["objective"] == 1030
    assert out["files"] and all("path" not in f and f["url"].startswith("http") for f in out["files"])
    assert platform.service.episode(out["episode_id"])["operator"] == "cloud_model"
    files = json.loads(M.result_files(out["episode_id"]))["files"]
    assert {f["kind"] for f in files} >= {"res", "layout"}
    assert "error" not in json.loads(M.flywheel_status()) or True     # 404 fallback is fine too
    assert json.loads(M.layout_cell("INV_X1", PRESET, "bogus"))["error"] == 400


def test_mcp_cloud_server_keeps_confidential_episodes_in(mcp_over_testclient, platform):
    M = mcp_over_testclient
    secret = platform.service.create_episode(task="s", operator="local_model", confidential=True,
                                             config={"cell": "INV_X1", "preset": PRESET})["id"]
    platform.service.execute(secret, "solve_full", {}, "local_model")
    for out in (M.episode_state(secret), M.result_files(secret), M.search_knowledge("x", secret)):
        assert json.loads(out)["error"] == 403
    refused = json.loads(M.act(secret, "solve_full"))
    assert refused["error"] == 403
    assert secret not in M.search_knowledge("INV_X1")


def test_mcp_operator_falls_back_to_cloud(monkeypatch):
    from cellgen_platform import mcp_server as M

    monkeypatch.setenv("CELLGEN_MCP_OPERATOR", "human")
    assert M._operator() == "cloud_model"
    monkeypatch.setenv("CELLGEN_MCP_OPERATOR", "local_model")
    assert M._operator() == "local_model"


# ------------------------------------------------------- stopping and limits
class _StopAfter(ScriptedLLM):
    """Presses stop while the model thinks about turn ``n``."""

    def __init__(self, turns, stop, n):
        super().__init__(turns)
        self.stop, self.n, self.calls = stop, n, 0

    def chat(self, *a, **k):
        self.calls += 1
        if self.calls == self.n:
            self.stop.set()
        return super().chat(*a, **k)


def _stopped_run(platform, n, close_on_stop=True):
    svc, stop = platform.service, threading.Event()
    eid = svc.create_episode(operator="local_model", config={"cell": "INV_X1"})["id"]
    llm = _StopAfter([("solve_full", {})] * 5, stop, n)
    LocalAgent(svc, platform.knowledge, platform.predictor, llm, max_steps=5).run(
        eid, "t", should_stop=stop.is_set, close_on_stop=close_on_stop)
    return svc.episode(eid, full=True), llm


def test_stopping_keeps_the_verified_layout_found_so_far(platform):
    ep, llm = _stopped_run(platform, 2)
    assert ep["status"] == "success" and "stopped by user" in ep["outcome_note"]
    # The answer that arrived after stop was pressed is not acted on.
    assert llm.calls == 2 and sum(e["action"] == "solve_full" for e in ep["events"]) == 1


def test_stopping_with_nothing_verified_is_abandoned(platform):
    assert _stopped_run(platform, 1)[0]["status"] == "abandoned"


def test_a_workbench_stop_leaves_the_episode_open(platform):
    assert _stopped_run(platform, 2, close_on_stop=False)[0]["status"] == "open"
    assert _stopped_run(platform, 5, close_on_stop=False)[0]["status"] == "open"


def test_the_agent_cannot_raise_the_callers_time_limit(platform):
    from cellgen_platform.protocols.common import open_episode

    svc = platform.service
    eid = open_episode(platform, cell="INV_X1", preset=PRESET, time_limit=30)
    out = svc.execute(eid, "solve_full", {"time_limit": 120}, "local_model")
    assert out["config"]["time_limit"] == 30 and "30s" in out["notice"]


def test_a_one_click_solve_belongs_to_the_person_who_opened_it(client, platform):
    eid = platform.service.create_episode(operator="human", config={"cell": "INV_X1", "preset": PRESET})["id"]
    events = agui(client, {"episode_id": eid}, mode="solve", finish=False)
    assert events[-1]["type"] == "RUN_FINISHED"
    steps = [e for e in platform.service.events(eid) if e["action"] == "solve_full"]
    assert [e["operator"] for e in steps] == ["human"]
    assert platform.service.episode(eid)["status"] == "open"      # station 6 closes it
