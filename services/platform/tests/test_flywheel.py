"""Flywheel orchestrator, conformance check, readiness and the night queue (docs/flywheel-design.md)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform import check as C
from cellgen_platform import flywheel as FW
from cellgen_platform.db import dumps

PRESET = "FinFET_4T_SH"


@pytest.fixture
def wheel(platform):
    yield platform.flywheel
    platform.flywheel.stop()


@pytest.fixture
def client(platform):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = platform
    return TestClient(app)


def episode(svc, via=1, split="train", confidential=False, operator="human"):
    eid = svc.create_episode(task="t", operator=operator, config={"cell": "INV_X1", "preset": PRESET},
                             split=split, confidential=confidential)["id"]
    svc.execute(eid, "solve_full", {}, operator=operator)
    svc.execute(eid, "set_objective_weights", {"via_cost": via}, operator=operator)
    svc.execute(eid, "solve_full", {}, operator=operator)
    svc.execute(eid, "finish", {"outcome": "success", "summary": "done"}, operator=operator)
    return eid


def inv(report, num):
    return next(i for i in report["invariants"] if i["id"] == num)


# ------------------------------------------------------------- orchestrator
def test_status_lists_every_flow_and_tick_runs_fake_stages(platform, wheel):
    calls = []
    wheel.stages.update({
        "precision": lambda **kw: calls.append("precision") or {"probed": 2},
        "predictor": lambda **kw: calls.append("predictor") or {"status": "skipped", "message": "x"},
        "weights": lambda **kw: calls.append("weights") or {"status": "unavailable"},
    })
    st = wheel.status()
    assert [f["id"] for f in st["flows"]] == [f"F{i}" for i in range(1, 14)]
    for f in st["flows"]:
        assert {"id", "name", "counts", "last_run", "last_result", "next_due", "available"} <= set(f)
    assert st["paused"] is False and st["queue"] == []

    out = wheel.tick()
    assert calls == ["precision", "predictor", "weights"]
    assert out["ran"]["precision"]["status"] == "ok" and out["ran"]["predictor"]["status"] == "skipped"
    assert out["ran"]["check"]["status"] in ("ok", "violation")
    rows = platform.db.query("SELECT stage, status, finished_at FROM flywheel_runs ORDER BY id")
    assert [r["stage"] for r in rows] == ["precision", "predictor", "check", "weights"]
    assert all(r["finished_at"] for r in rows)
    f3 = next(f for f in wheel.status()["flows"] if f["id"] == "F3")
    assert f3["last_result"]["status"] == "ok" and f3["last_run"]

    wheel.tick(["weights"])
    assert calls[-1] == "weights"
    with pytest.raises(ValueError):
        wheel.tick(["nope"])


def test_stage_error_is_recorded_not_raised(platform, wheel):
    wheel.stages["predictor"] = lambda **kw: 1 / 0
    out = wheel.tick(["predictor"])
    assert out["ran"]["predictor"]["status"] == "error"
    assert "ZeroDivisionError" in out["ran"]["predictor"]["error"]


def test_missing_interfaces_degrade_gracefully(platform, wheel, monkeypatch):
    monkeypatch.setattr(FW, "_try_import", lambda name: None)
    monkeypatch.delattr(type(platform.predictor), "maybe_retrain", raising=False)
    out = wheel.tick(["precision", "weights"])
    assert out["ran"]["precision"]["status"] == "unavailable"
    assert out["ran"]["weights"]["status"] == "unavailable"
    st = wheel.status()
    assert next(f for f in st["flows"] if f["id"] == "F9")["available"] is False


def test_on_finish_enqueues_and_never_raises(platform, wheel):
    s = platform.settings
    s.flywheel_predictor_every, s.flywheel_precision_every, s.flywheel_check_every = 1, 2, 3
    ran = []
    for name in ("precision", "predictor", "check"):
        wheel.stages[name] = (lambda n: (lambda **kw: ran.append(n) or {}))(name)
    episode(platform.service)
    assert list(wheel._queue) == ["predictor"]
    episode(platform.service)
    assert set(wheel._queue) == {"predictor", "precision"}      # deduplicated
    wheel.tick([])                                              # due stages + drain the queue
    assert {"predictor", "precision"} <= set(ran) and not wheel._queue

    # A broken hook state never reaches the service.
    wheel.counters = None
    eid = episode(platform.service)
    assert platform.service.episode(eid)["status"] == "success"


def test_background_worker_runs_queue_pause_resume_stop(platform, wheel):
    done = threading.Event()
    wheel.stages["predictor"] = lambda **kw: done.set() or {}
    wheel.auto = True
    wheel.pause()
    wheel.enqueue("predictor")
    time.sleep(0.3)
    assert not done.is_set() and wheel._queue
    wheel.resume()
    assert done.wait(5)
    assert wheel.running
    wheel.stop()
    assert not wheel.running


def test_auto_default_only_for_main_store(platform):
    assert platform.flywheel.auto is False          # tmp data dir: tests never self-run


# ---------------------------------------------------------- conformance check
def test_check_clean_platform_passes(platform):
    episode(platform.service)
    episode(platform.service, via=2)
    rep = C.run(platform.db, platform.settings.data_dir)
    assert rep["ok"], [i for i in rep["invariants"] if not i["ok"]]
    assert {i["id"] for i in rep["invariants"]} == {1, 2, 5, 6, 7}


def test_check_inv1_event_sourcing(platform):
    svc = platform.service
    eid = episode(svc)
    platform.db.execute("UPDATE events SET seq = seq + 10 WHERE episode_id=? AND seq=2", (eid,))
    bad = svc.create_episode(task="t", operator="human", config={"cell": "INV_X1", "preset": PRESET})["id"]
    platform.db.execute("UPDATE episodes SET status='success', closed_at=1 WHERE id=?", (bad,))
    rep = C.run(platform.db)
    rules = {v["rule"] for v in inv(rep, 1)["violations"]}
    assert not rep["ok"] and {"seq", "success_unverified"} <= rules


def test_check_inv2_test_split_leak(platform):
    eid = episode(platform.service)                      # ingested as train
    platform.db.execute("UPDATE episodes SET split='test' WHERE id=?", (eid,))
    exp = platform.settings.exports_dir
    (exp / "sft-x.jsonl").write_text(json.dumps({"id": eid}) + "\n", encoding="utf-8")
    (exp / "eval-set.jsonl").write_text(json.dumps({"id": eid}) + "\n", encoding="utf-8")  # eval sets are fine
    i2 = inv(C.run(platform.db), 2)
    where = {v["where"] for v in i2["violations"]}
    assert not i2["ok"] and {"cases", "playbook.evidence", "playbook_log", "export"} <= where
    assert all(v.get("file") != "eval-set.jsonl" for v in i2["violations"])


def test_check_inv5_counts(platform):
    episode(platform.service)
    pid = platform.db.one("SELECT id FROM playbook WHERE helpful > 0")["id"]
    platform.db.execute("UPDATE playbook SET helpful = helpful + 1 WHERE id=?", (pid,))
    i5 = inv(C.run(platform.db), 5)
    assert not i5["ok"] and i5["violations"][0]["entry"] == pid
    # Counting the same entry twice for one episode.
    platform.db.execute("UPDATE playbook SET helpful = helpful - 1 WHERE id=?", (pid,))
    # _count itself refuses a repeat, so the second row is written behind its back.
    platform.knowledge._count(pid, "neutral", "ep_dupdupdup0", 1)
    platform.knowledge._log(pid, "COUNT", {"verdict": "neutral", "seq": 2, "source": "solve"}, "ep_dupdupdup0")
    platform.db.execute("UPDATE playbook SET neutral = neutral + 1 WHERE id=?", (pid,))
    i5 = inv(C.run(platform.db), 5)
    assert any(v["rule"] == "once_per_episode" for v in i5["violations"])


def test_check_inv5_merge_is_not_a_violation(platform):
    db = platform.db
    k = platform.knowledge
    a = k._add_insight([], "insight about via cost alpha", None)["id"]
    b = k._add_insight([], "a completely different second insight", None)["id"]
    k._count(a, "helpful", "ep_aaaaaaaaaa", None, source="reflector")
    k._count(b, "helpful", "ep_bbbbbbbbbb", None, source="reflector")
    db.execute("UPDATE playbook SET helpful=helpful+1 WHERE id=?", (a,))
    db.execute("UPDATE playbook SET status='retired' WHERE id=?", (b,))
    k._log(b, "MERGE", {"into": a}, None)
    assert inv(C.run(db), 5)["ok"]


def test_check_inv6_active_needs_verified_evidence_and_precision(platform):
    db = platform.db
    db.execute("INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, helpful, evidence, status)"
               " VALUES ('pb-9999', 0, 0, '', 'x', 'solve_full', 0, ?, 'active')",
               (dumps([{"episode": "ep_nothere00", "verdict": "helpful"}]),))
    i6 = inv(C.run(db), 6)
    assert not i6["ok"] and i6["violations"][0]["rule"] == "no_verified_evidence"

    eid = episode(platform.service)
    db.execute("UPDATE playbook SET evidence=? WHERE id='pb-9999'", (dumps([{"episode": eid}]),))
    if "precision_lb" not in {r["name"] for r in db.query("PRAGMA table_info(playbook)")}:
        db.execute("ALTER TABLE playbook ADD COLUMN precision_lb REAL")
    db.execute("UPDATE playbook SET precision_lb=0.3 WHERE id='pb-9999'")
    platform.settings.precision_min = 0.8
    i6 = inv(C.run(db, settings=platform.settings), 6)
    assert [v["rule"] for v in i6["violations"] if v["entry"] == "pb-9999"] == ["precision"]
    db.execute("UPDATE playbook SET precision_lb=0.9 WHERE id='pb-9999'")
    i6 = inv(C.run(db, settings=platform.settings), 6)
    assert not [v for v in i6["violations"] if v["entry"] == "pb-9999"]


def test_check_inv7_confidential(platform):
    svc = platform.service
    secret = episode(svc, confidential=True)
    (platform.settings.exports_dir / "sft" / "v1").mkdir(parents=True)
    (platform.settings.exports_dir / "sft" / "v1" / "train.jsonl").write_text(
        json.dumps({"id": secret}) + "\n", encoding="utf-8")
    cloud = svc.create_episode(task="t", operator="cloud_model", config={"cell": "INV_X1", "preset": PRESET})["id"]
    svc.record_message(cloud, "user", f"Similar case {secret}")
    i7 = inv(C.run(platform.db), 7)
    assert {v["where"] for v in i7["violations"]} >= {"export", "cloud_message"}


def test_check_cli_exit_codes(platform, capsys):
    episode(platform.service)
    assert C.main(["--data", str(platform.settings.data_dir)]) == 0
    platform.db.execute("UPDATE playbook SET harmful = harmful + 3")
    assert C.main(["--data", str(platform.settings.data_dir)]) == 1
    assert "不變式 5" in capsys.readouterr().out


# ------------------------------------------------------------- HTTP + health
def test_endpoints(platform, client):
    episode(platform.service)
    st = client.get("/api/platform/flywheel/status").json()
    assert len(st["flows"]) == 13
    platform.flywheel.stages["precision"] = lambda **kw: {"probed": 0}
    r = client.post("/api/platform/flywheel/tick", json={"stages": ["precision"]})
    assert r.status_code == 200 and r.json()["ran"]["precision"]["status"] == "ok"
    assert client.post("/api/platform/flywheel/tick", json={}).status_code == 200
    assert client.post("/api/platform/flywheel/tick", json={"stages": ["bogus"]}).status_code == 400
    assert client.post("/api/platform/flywheel/pause").json()["paused"] is True
    assert client.get("/api/platform/flywheel/status").json()["paused"] is True
    assert client.post("/api/platform/flywheel/resume").json()["paused"] is False
    assert client.get("/api/platform/check").json()["ok"] is True
    from cellgen_platform import promotions
    promotions.record(platform.db, "predictor", "3", "promoted", "better", {"acc": 0.8})
    promotions.record(platform.db, "knowledge", "pb-0001", "rejected", "low precision")
    rows = client.get("/api/platform/promotions", params={"kind": "predictor"}).json()["promotions"]
    assert len(rows) == 1 and rows[0]["metrics"] == {"acc": 0.8}
    assert len(client.get("/api/platform/promotions").json()["promotions"]) == 2


def test_health_ollama_up(platform, client, monkeypatch):
    seen = []

    def fake(url, timeout=2.0):
        seen.append(url)
        return {"models": [{"name": platform.settings.llm_model}]}

    monkeypatch.setattr(FW, "_http_get_json", fake)
    r = client.get("/api/platform/health/ready").json()
    comps = r["components"]
    assert set(comps) >= {"db", "engine", "solver", "ollama", "predictor", "knowledge", "verifier", "weights",
                          "experiments", "flywheel"}
    assert comps["ollama"]["ok"] and seen[0].endswith("/api/tags") and "/v1" not in seen[0]
    for c in comps.values():
        assert {"ok", "message", "fix"} <= set(c)
    assert r["ready"] is comps["db"]["ok"] and comps["engine"]["ok"] and comps["solver"]["ok"]


def test_health_ollama_down_or_model_missing(platform, monkeypatch):
    def down(url, timeout=2.0):
        raise ConnectionError("refused")

    monkeypatch.setattr(FW, "_http_get_json", down)
    c = FW.readiness(platform)["components"]["ollama"]
    assert not c["ok"] and c["message"] == "Ollama 沒開" and c["fix"] == "執行 ollama serve"

    monkeypatch.setattr(FW, "_http_get_json", lambda url, timeout=2.0: {"models": [{"name": "other:1b"}]})
    c = FW.readiness(platform)["components"]["ollama"]
    assert not c["ok"] and "ollama pull" in c["fix"]
    # Ollama is optional: the platform is still ready without it.
    assert FW.readiness(platform)["components"]["db"]["ok"]


# ---------------------------------------------------------------- night queue
def test_night_dry_run_lists_every_stage(tmp_path, capsys):
    out = FW.run_night(dry_run=True, night_dir=tmp_path / "night")
    keys = [s["key"] for s in out["stages"]]
    assert keys == ["a", "b", "c", "d", "e", "f"]
    assert not (tmp_path / "night").exists()               # a dry run writes nothing
    text = "\n".join(out["plan"])
    a = out["stages"][0]
    if not a["skip"]:
        assert "exp1_gate run --seeds 1" in text and "exp1_gate report" in text
    assert "cellgen_platform.check" in text
    only = FW.run_night({"c", "f"}, dry_run=True, night_dir=tmp_path / "night")
    assert [s["key"] for s in only["stages"]] == ["c", "f"]
    assert FW.main(["night", "--dry-run", "--only", "f"]) == 0
    assert "[f]" in capsys.readouterr().out


def test_night_runs_steps_with_budget_and_continues(tmp_path, monkeypatch):
    import sys

    def plan(only=None, budgets=None, **kw):
        return [FW.NightStage("x", "fails", 30, [{"label": "boom", "cmd": [sys.executable, "-c", "raise SystemExit(3)"]}]),
                FW.NightStage("y", "slow", 1, [{"label": "sleep", "cmd": [sys.executable, "-c",
                                                                           "import time; time.sleep(30)"]}]),
                FW.NightStage("z", "skipped", 10, [], skip="no"),
                FW.NightStage("w", "ok", 30, [{"label": "hi", "cmd": [sys.executable, "-c", "print('hi')"]}])]

    monkeypatch.setattr(FW, "night_plan", plan)
    out = FW.run_night(night_dir=tmp_path)
    st = {r["key"]: r["status"] for r in out["results"]}
    assert st == {"x": "exit 3", "y": "timeout", "z": "skipped", "w": "ok"}
    day = next(tmp_path.iterdir())
    assert (day / "summary.md").is_file() and "hi" in (day / "w.log").read_text(encoding="utf-8")


# ------------------------------------------------- the wheel must not feed itself
def test_probe_episodes_do_not_trigger_more_probes(platform):
    svc, wheel = platform.service, platform.flywheel
    before = wheel.counters["closed"]
    eid = svc.create_episode(operator="script", config={"cell": "INV_X1"}, tags=["probe", "probe:pb-0001"])["id"]
    svc.close(eid, "abandoned", "probe")
    assert wheel.counters["closed"] == before
    episode(svc)
    assert wheel.counters["closed"] == before + 1


def test_a_run_cut_off_by_a_restart_is_not_shown_as_running(platform):
    from cellgen_platform.flywheel import Flywheel

    platform.db.execute("INSERT INTO flywheel_runs (stage, started_at, status, detail) VALUES ('precision', 1, 'running', '{}')")
    assert Flywheel(platform, auto=False).status()["stages"]["precision"]["status"] == "interrupted"


def test_night_runs_stages_in_the_order_given():
    from cellgen_platform.flywheel import night_plan

    assert [s.key for s in night_plan(["d", "c"])] == ["d", "c"]
