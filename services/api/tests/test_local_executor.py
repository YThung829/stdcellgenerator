"""Experiments without a broker: the in-process executor.

A fake engine (``src/cellgen/run.py`` in a temp dir) stands in for the solver,
so the real ``RunExecutor`` subprocess path -- workspace, plugin artifact, log
file, result collection, cancel -- runs in milliseconds.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

from cellgen_api.experiments import ExperimentService, ExperimentSpec  # noqa: E402
from cellgen_api.store import FileStore  # noqa: E402

FAKE_RUN = r'''
import argparse, json, os, sys, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--preset"); ap.add_argument("--cell"); ap.add_argument("--output-dir")
ap.add_argument("--plugin-dir"); ap.add_argument("--override", action="append", default=[])
a = ap.parse_args()
print(f"fake solve {a.cell} on {a.preset}", flush=True)
if a.plugin_dir:
    print("plugins: " + ",".join(sorted(p.name for p in Path(a.plugin_dir).glob("*.py"))), flush=True)
for o in a.override:
    print(f"override {o}", flush=True)
if a.cell == "HANG":
    while True:
        print("still solving", flush=True)
        time.sleep(0.2)
for i in range(int(os.environ.get("FAKE_STEPS", "3"))):
    print(f"step {i}", flush=True)
    time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
if a.cell == "BROKEN":
    print("error: no solution", flush=True)
    sys.exit(2)
out = Path(a.output_dir)
(out / "result").mkdir(parents=True, exist_ok=True)
(out / "result" / f"{a.cell}.res").write_text("** Objective value: 1021.0\n", encoding="utf-8")
(out / "run.json").write_text(json.dumps({"results": {a.cell: "OPTIMAL"}}), encoding="utf-8")
print("Elapsed time: 0.5 seconds", flush=True)
'''


@pytest.fixture
def engine(tmp_path):
    root = tmp_path / "engine"
    (root / "src" / "cellgen").mkdir(parents=True)
    (root / "src" / "__init__.py").write_text("")
    (root / "src" / "cellgen" / "__init__.py").write_text("")
    (root / "src" / "cellgen" / "run.py").write_text(FAKE_RUN, encoding="utf-8")
    return root


@pytest.fixture
def make_service(tmp_path, engine, monkeypatch):
    monkeypatch.setenv("CELLGEN_REDIS_URL", "redis://127.0.0.1:1/0")
    made = []

    def make(executor="in-process", **kw):
        svc = ExperimentService(FileStore(tmp_path / "store"), executor=executor, engine_src=engine,
                                run_root=tmp_path / "runs", **kw)
        made.append(svc)
        return svc

    yield make
    for svc in made:
        svc.shutdown()


def spec(**kw):
    return ExperimentSpec(name=kw.pop("name", "exp"), preset="FinFET_4T_SH",
                          cells=kw.pop("cells", ["INV_X1"]), max_time=30, **kw)


def wait_all(svc, exp_id, timeout=60):
    for r in svc.runs_of(exp_id):
        svc.wait_local(r["_id"], timeout)
    return svc.get(exp_id)


def wait_status(svc, run_id, status, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if (svc.run(run_id) or {}).get("status") == status:
            return svc.run(run_id)
        time.sleep(0.1)
    raise AssertionError(f"{run_id} never reached {status}: {svc.run(run_id)}")


def test_runs_execute_without_a_broker(make_service):
    svc = make_service(max_workers=2)
    exp = svc.create(spec(cells=["INV_X1", "NAND2_X1"], overrides=["via_cost=4"]))
    exp = wait_all(svc, exp["_id"])
    assert exp["status"] == "done"
    for r in exp["runs"]:
        assert r["status"] == "done" and r["solver_status"] == "OPTIMAL"
        assert r["objective"] == 1021.0 and r["executor"] == "in-process"
        assert Path(r["artifacts"]["res"]).is_file()
        log = Path(r["artifacts"]["log"]).read_text(encoding="utf-8")
        assert "override via_cost=4" in log and "max_time.time=30" in log
    assert svc.executor_info()["kind"] == "in-process"


def test_a_failed_run_is_recorded(make_service):
    svc = make_service()
    exp = wait_all(svc, svc.create(spec(cells=["BROKEN"]))["_id"])
    run = exp["runs"][0]
    assert run["status"] == "failed" and "no solution" in run["error"]


def test_auto_falls_back_to_in_process_without_a_broker(make_service):
    svc = make_service(executor="auto")
    info = svc.executor_info()
    assert info["kind"] == "in-process" and info["broker"] is False and info["max_workers"] == 2
    exp = wait_all(svc, svc.create(spec())["_id"])
    assert exp["runs"][0]["status"] == "done"


def test_celery_mode_still_leaves_runs_pending(make_service):
    svc = make_service(executor="celery")
    run = svc.create(spec())["runs"][0]
    assert run["status"] == "pending" and run.get("dispatch_error")
    assert svc.executor_info()["kind"] == "none"


def test_an_exported_artifact_runs_in_an_experiment(make_service):
    svc = make_service()
    svc.store.put("artifacts", "art_1", {"_id": "art_1", "name": "rows", "artifact": {
        "plugins": [{"path": "plugins/keep_rows.py", "source": "# @constraint(id='keep_rows')\n"}],
        "manifest": {"plugins": [{"id": "keep_rows", "enabled": True, "params": {}}], "builtins": []},
        "engine_patch": ""}})
    exp = wait_all(svc, svc.create(spec(artifact_id="art_1"))["_id"])
    run = exp["runs"][0]
    assert run["status"] == "done"
    assert "plugins: keep_rows.py" in Path(run["artifacts"]["log"]).read_text(encoding="utf-8")
    rec = svc.bridge_record(svc.run(run["_id"]))
    assert rec["artifact_id"] == "art_1" and rec["artifact"]["plugins"][0]["path"] == "plugins/keep_rows.py"


def test_cancel_stops_a_running_run_and_a_queued_one(make_service):
    svc = make_service(max_workers=1)
    exp = svc.create(spec(cells=["HANG", "INV_X1"]))
    runs = {r["cell"]: r["_id"] for r in exp["runs"]}
    wait_status(svc, runs["HANG"], "running")
    queued = svc.cancel_run(runs["INV_X1"])
    assert queued["status"] == "cancelled"
    time.sleep(0.5)
    svc.cancel_run(runs["HANG"])
    svc.wait_local(runs["HANG"], 30)
    svc.wait_local(runs["INV_X1"], 30)
    assert svc.run(runs["HANG"])["status"] == "cancelled"
    assert svc.run(runs["INV_X1"])["status"] == "cancelled"
    assert "objective" not in svc.run(runs["INV_X1"]) or svc.run(runs["INV_X1"]).get("objective") is None


def test_on_finish_gets_a_flat_record(make_service):
    svc = make_service()
    seen = []
    svc.on_finish.append(seen.append)
    exp = wait_all(svc, svc.create(spec(overrides=["via_cost=4"]))["_id"])
    assert len(seen) == 1
    rec = seen[0]
    assert rec["id"] == exp["runs"][0]["_id"] and rec["experiment_id"] == exp["_id"]
    assert (rec["preset"], rec["cell"], rec["status"]) == ("FinFET_4T_SH", "INV_X1", "OPTIMAL")
    assert rec["overrides"] == ["via_cost=4"] and rec["objective"] == 1021.0
    assert Path(rec["artifacts"]["res"]).is_file() and rec["output_dir"]
    # Reading again does not notify twice.
    svc.get(exp["_id"])
    svc.run(rec["id"])
    assert len(seen) == 1


def test_runs_finished_by_a_worker_are_noticed_once(make_service):
    """The Celery worker writes the store; the API notifies when it first sees the run."""
    svc = make_service(executor="celery")
    seen = []
    svc.on_finish.append(seen.append)
    run = svc.create(spec())["runs"][0]
    svc.store.put("runs", run["_id"], {**svc.run(run["_id"]), "status": "done", "solver_status": "FEASIBLE",
                                        "objective": 1000.0})
    svc.run(run["_id"])
    svc.get(run["experiment_id"])
    assert [r["id"] for r in seen] == [run["_id"]] and seen[0]["status"] == "FEASIBLE"


# ------------------------------------------------------------------ HTTP
@pytest.fixture
def client(make_service):
    import httpx

    from cellgen_api.main import app

    svc = make_service()
    app.state.experiments = svc
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60), svc


async def test_executor_endpoint(client):
    c, _ = client
    body = (await c.get("/api/experiments/executor")).json()
    assert body["kind"] == "in-process" and body["mode"] == "in-process"


async def test_the_log_streams_while_an_in_process_run_is_live(client, monkeypatch):
    c, svc = client
    monkeypatch.setenv("FAKE_STEPS", "6")
    monkeypatch.setenv("FAKE_SLEEP", "0.2")
    exp = (await c.post("/api/experiments", json={"name": "e", "preset": "FinFET_4T_SH",
                                                   "cells": ["INV_X1"], "max_time": 30})).json()
    run_id = exp["runs"][0]["_id"]
    text = ""
    async with c.stream("GET", f"/api/runs/{run_id}/log") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        async for chunk in resp.aiter_text():
            text += chunk
    assert "step 5" in text and "event: end" in text
    assert "live streaming unavailable" not in text
    svc.wait_local(run_id, 30)
    assert (await c.get(f"/api/runs/{run_id}")).json()["status"] == "done"


async def test_finished_runs_reach_the_platform(client, tmp_path):
    """API -> platform: a finished in-process run becomes an episode (F9)."""
    pytest.importorskip("cellgen_platform")
    from cellgen_platform.config import REPO_ROOT, Settings
    from cellgen_platform.platform import Platform

    from cellgen_api.main import app, install_bridge

    c, svc = client
    p = Platform(Settings(data_dir=tmp_path / "pdata", engine_src=REPO_ROOT / "engine"))
    app.state.platform = p
    try:
        install_bridge(app)
        exp = (await c.post("/api/experiments", json={"name": "e", "preset": "FinFET_4T_SH",
                                                       "cells": ["INV_X1"], "max_time": 30})).json()
        run_id = exp["runs"][0]["_id"]
        svc.wait_local(run_id, 30)
        row = p.db.one("SELECT * FROM bridge_runs WHERE run_id=?", (run_id,))
        assert row is not None
        ep = p.service.episode(row["episode_id"])
        assert ep["operator"] == "script" and f"exp:{exp['_id']}" in ep["tags"]
        # The fake .res has no layout body: recorded, but not verified.
        assert ep["status"] == "unverified"
        again = (await c.post(f"/api/platform/bridge/import-run/{run_id}")).json()
        assert again == {"episode_id": row["episode_id"], "imported": False}
    finally:
        app.state.platform = None
        wheel = getattr(p, "flywheel", None)
        if wheel is not None and hasattr(wheel, "stop"):
            wheel.stop()


def test_a_run_lost_in_an_api_restart_is_closed(tmp_path, engine):
    store = FileStore(tmp_path / "store")
    store.put("runs", "run_lost", {"_id": "run_lost", "status": "running", "executor": "in-process"})
    store.put("runs", "run_queue", {"_id": "run_queue", "status": "pending"})      # Celery's: left alone
    svc = ExperimentService(store, executor="in-process", engine_src=engine, run_root=tmp_path / "runs")
    seen = []
    svc.on_finish.append(seen.append)
    try:
        lost = svc.run("run_lost") if hasattr(svc, "run") else store.get("runs", "run_lost")
        assert lost["status"] == "failed" and "重新啟動" in lost["error"]
        assert store.get("runs", "run_queue")["status"] == "pending"
        assert seen == []
    finally:
        svc.shutdown()


def test_reading_the_store_while_a_run_writes_it(tmp_path):
    """On Windows a read that met the rename failed with "Permission denied": a 500 for the page."""
    import threading

    from cellgen_api.store import FileStore
    store, stop, errors = FileStore(tmp_path / "s"), threading.Event(), []
    store.put("runs", "r1", {"_id": "r1", "n": 0})

    def write():
        n = 0
        while not stop.is_set():
            n += 1
            store.put("runs", "r1", {"_id": "r1", "n": n, "log": "x" * 2000})

    def read():
        while not stop.is_set():
            try:
                assert store.get("runs", "r1")["_id"] == "r1" and len(store.list("runs")) == 1
            except Exception as exc:
                errors.append(repr(exc))
                return

    threads = [threading.Thread(target=f) for f in (write, read, read)]
    [t.start() for t in threads]
    time.sleep(1.5)
    stop.set()
    [t.join() for t in threads]
    assert errors == [] and store.get("runs", "missing") is None
