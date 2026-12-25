"""End-to-end: every flow of the data flywheel, connected (docs/flywheel-design.md §2).

One platform on a temp dir with the fake solver (objective = 1000 + 10*via_cost
- 100*insert_num_db). Operators -- a local agent with a scripted model, the
experiment bridge, AG-UI and A2A callers -- produce episodes, and closing them
must feed:

* the explicit tier: counts -> precision gate -> VERIFIED in the briefing,
  with the ids shown and cited recorded (attribution);
* the implicit tier: samples -> a gated predictor version -> its ranking in
  the briefing, logged for calibration;
* the weight tier: an SFT export without test-split or confidential episodes;
* the dev-zone backlog, the flywheel status and the conformance check;

with confidential data kept from cloud operators throughout.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.platform import Platform
from tests.conftest import FakeRunner

PRESET = "FinFET_4T_SH"


class ScriptLLM:
    """A chat client that plays back (tool, args, text) turns."""

    model = "fake"

    def __init__(self, calls):
        self.calls = list(calls)

    def chat(self, messages, tools=None, temperature=0.3, **kw):
        if not self.calls:
            return {"content": "done", "tool_calls": None}
        name, args, text = self.calls.pop(0)
        return {"content": text, "tool_calls": [
            {"id": f"c{len(self.calls)}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def fw(tmp_path, monkeypatch):
    env = {"PRECISION_MIN_SUPPORT": "5", "PRECISION_MIN": "0.5", "PREDICTOR_RETRAIN_EVERY": "4",
           "PREDICTOR_MIN_SAMPLES": "6", "PLAYBOOK_THRESHOLD": "2", "FLYWHEEL_REFLECT": "0",
           "LLM_REFLECTOR": "0"}
    for k, v in env.items():
        monkeypatch.setenv(f"CELLGEN_{k}", v)
    s = Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine")
    p = Platform(s, runner=FakeRunner(tmp_path / "runs"))
    yield p
    wheel = getattr(p, "flywheel", None)
    for stop in ("stop", "pause"):
        if wheel is not None and hasattr(wheel, stop):
            getattr(wheel, stop)()
            break


@pytest.fixture
def client(fw):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = fw
    return TestClient(app)


def agent_episode(p, note="trying via cost 1", confidential=False, split="train"):
    from cellgen_platform.agent import LocalAgent

    eid = p.service.create_episode(task="improve INV_X1", operator="local_model",
                                   config={"cell": "INV_X1", "preset": PRESET},
                                   confidential=confidential, split=split)["id"]
    llm = ScriptLLM([("solve_full", {}, "baseline first"),
                     ("set_objective_weights", {"via_cost": 1}, note),
                     ("solve_full", {}, "re-solve"),
                     ("finish", {"outcome": "success", "summary": "via cost 1 helps"}, "done")])
    LocalAgent(p.service, p.knowledge, p.predictor, llm).run(eid, "improve INV_X1")
    return eid


def via_entry(client):
    entries = client.get("/api/platform/knowledge/playbook").json()["entries"]
    hits = [e for e in entries if e.get("action") and "set_objective_weights" in e["action"]
            and "via_cost" in e["action"] and e["helpful"] > 0]
    assert hits, f"no counted entry for via_cost: {[e.get('action') for e in entries]}"
    return max(hits, key=lambda e: e["helpful"])


def drain(p):
    """Let the flywheel's background stages finish before asserting on them."""
    wheel = getattr(p, "flywheel", None)
    if wheel is not None and hasattr(wheel, "tick"):
        wheel.tick()


def test_every_flow_is_connected(fw, client):
    p = fw

    # F1 operate + F2 ingest: six agent episodes in which via_cost 1 helps.
    eids = [agent_episode(p) for _ in range(6)]
    assert all(p.service.episode(e)["status"] == "success" for e in eids)
    drain(p)

    # F3 precision gate: the entry has support and a Wilson bound above the bar.
    e = via_entry(client)
    assert e["fired"] >= 5 and e["correct"] >= 5
    assert e["precision_lb"] >= 0.5 and e["verified"] is True

    # F4 briefing: VERIFIED with its precision, and what was shown is recorded.
    probe = p.service.create_episode(task="t", operator="local_model",
                                     config={"cell": "INV_X1", "preset": PRESET})["id"]
    p.service.execute(probe, "solve_full", {}, operator="local_model")
    brief = p.knowledge.context_for_agent(p.service.state(probe), episode_id=probe, turn=1)
    assert f"[{e['id']}] VERIFIED, DO" in brief and "precision" in brief
    shown = client.get("/api/platform/knowledge/attribution", params={"episode_id": probe}).json()
    assert any(r["entry_id"] == e["id"] for r in shown["rows"])

    # Attribution: an episode whose note cites the id marks it cited.
    cited = agent_episode(p, note=f"following [{e['id']}]")
    drain(p)
    att = client.get("/api/platform/knowledge/attribution", params={"entry_id": e["id"]}).json()
    assert any(r["episode_id"] == cited and r["cited"] for r in att["rows"])

    # F5 implicit training: a gated version is active and the decision recorded.
    # The regressor needs >= 10 feasible samples in the training fold (about 80%).
    for _ in range(8):
        agent_episode(p)
    p.predictor.maybe_retrain(min_new=1)
    info = client.get("/api/platform/predictor").json()
    assert info.get("active_version") is not None
    promos = client.get("/api/platform/promotions", params={"kind": "predictor"}).json()
    rows = promos["promotions"] if isinstance(promos, dict) else promos
    assert rows and rows[0]["kind"] == "predictor"

    # F6 implicit use: the agent's brief carries the ranking, logged for calibration.
    agent_episode(p)
    cal = client.get("/api/platform/predictor/calibration").json()
    assert cal["per_version"], cal

    # F7 weight tier: an SFT export, without test-split or confidential episodes.
    test_ep = agent_episode(p, split="test")
    secret = agent_episode(p, confidential=True)
    out = client.post("/api/platform/weights/export", json={"include_recovery": True}).json()
    assert out.get("records", out.get("count", 0)) > 0, out
    text = json.dumps(out)
    path = out.get("path") or out.get("jsonl") or ""
    if path:
        from pathlib import Path

        text += Path(path).read_text(encoding="utf-8")
    assert test_ep not in text and secret not in text

    # F12 data class: the confidential episode's evidence is not shown to cloud operators.
    drain(p)
    e = via_entry(client)
    st = p.service.state(probe)
    local = p.knowledge.context_for_agent(st, operator="local_model")
    cloud = p.knowledge.context_for_agent(st, operator="cloud_model")
    assert e["id"] in local
    if e.get("data_class") == "confidential":
        assert e["id"] not in cloud
    assert secret not in cloud

    # F9 experiment bridge: an external run goes through the same verify path and is ingested.
    from cellgen_platform import bridge

    run = {"id": "run-e2e-1", "experiment_id": "exp-e2e", "preset": PRESET, "cell": "INV_X1",
           "status": "OPTIMAL", "objective": 1030.0, "overrides": {}, "artifact_id": None}
    try:
        ext = bridge.import_run(p, run)
    except Exception as exc:  # the run has no layout files in this fixture
        pytest.fail(f"import_run failed on a minimal run record: {exc!r}")
    assert ext and bridge.import_run(p, run) == ext, "import must be idempotent"
    assert p.service.episode(ext)["status"] != "open"

    # F10 dev-zone backlog: a list, even when empty.
    backlog = client.get("/api/platform/devzone/backlog").json()
    assert isinstance(backlog.get("items", backlog), list)

    # F13 + orchestration: status for every flow, a tick, and a clean conformance check.
    status = client.get("/api/platform/flywheel/status").json()
    ids = {f["id"] for f in status["flows"]}
    assert {f"F{i}" for i in range(1, 14)} <= ids
    assert client.post("/api/platform/flywheel/tick", json={}).status_code == 200
    check = client.get("/api/platform/check").json()
    assert check["ok"], [i for i in check["invariants"] if not i["ok"]]

    ready = client.get("/api/platform/health/ready").json()
    assert "components" in ready and "db" in ready["components"]


def test_agents_reach_it_through_ag_ui_and_a2a(fw, client):
    # AG-UI: a one-shot solve streams the standard event sequence.
    body = {"threadId": "t1", "runId": "r1", "state": {"cell": "INV_X1", "preset": PRESET, "time_limit": 30},
            "messages": [{"id": "m1", "role": "user", "content": "排這顆 cell"}], "tools": [], "context": [],
            "forwardedProps": {"mode": "solve"}}
    with client.stream("POST", "/api/platform/agui", json=body) as r:
        assert r.status_code == 200
        events = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    kinds = [ev["type"] for ev in events]
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
    assert "STATE_SNAPSHOT" in kinds
    eid = events[-1]["result"]["episode_id"]
    assert fw.service.episode(eid)["status"] != "open"

    # A2A: the agent card and a layout task over JSON-RPC.
    card = client.get("/.well-known/agent-card.json").json()
    assert {s["id"] for s in card["skills"]} >= {"layout-cell"}
    msg = {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"message": {
        "role": "user", "messageId": "m-1", "kind": "message",
        "parts": [{"kind": "data", "data": {"skill": "layout-cell", "cell": "INV_X1",
                                            "preset": PRESET, "mode": "solve"}}]}}}
    task = client.post("/api/platform/a2a", json=msg).json()["result"]
    for _ in range(50):
        if task["status"]["state"] in ("completed", "failed", "canceled"):
            break
        task = client.post("/api/platform/a2a", json={"jsonrpc": "2.0", "id": 2, "method": "tasks/get",
                                                      "params": {"id": task["id"]}}).json()["result"]
    assert task["status"]["state"] == "completed", task
    assert task.get("artifacts")
