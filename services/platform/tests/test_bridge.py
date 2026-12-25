"""The bridge: experiment runs -> episodes (F9), dev-zone backlog (F10), artifacts as blocks."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform import bridge
from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.db import dumps, now
from cellgen_platform.modelconfig import ModelConfig
from cellgen_platform.platform import Platform
from tests.conftest import FakeRunner

PRESET = "FinFET_4T_SH"
PLUGIN = '''from src.cellgen.plugins import constraint


@constraint(id="art_keep_rows", stage="placement", description="keep rows aligned")
def keep_rows(ctx, params):
    return None
'''
ARTIFACT = {"sandbox_id": "sb_1", "name": "rows", "description": "", "engine_baseline": "",
            "plugins": [{"path": "plugins/keep_rows.py", "source": PLUGIN}],
            "manifest": {"plugins": [{"id": "art_keep_rows", "enabled": True, "params": {}}], "builtins": []},
            "engine_patch": "", "changed_files": []}


def _stop(p):
    wheel = getattr(p, "flywheel", None)
    for stop in ("stop", "pause"):
        if wheel is not None and hasattr(wheel, stop):
            getattr(wheel, stop)()
            break


@pytest.fixture
def plat(tmp_path):
    s = Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine")
    s.predictor_min_samples = 8
    s.playbook_threshold = 2
    docs = [{"_id": "art_1", "name": "rows", **ARTIFACT}]
    p = Platform(s, runner=FakeRunner(tmp_path / "runs"), artifacts=lambda: docs)
    yield p
    _stop(p)


def fake_run(tmp_path, run_id="run-1", **cfg) -> dict:
    """A finished run whose output files are real-format, like an experiment's."""
    out = FakeRunner(tmp_path / f"exp-{run_id}").solve(ModelConfig(preset=PRESET, cell="INV_X1", **cfg))
    return {"id": run_id, "experiment_id": "exp-1", "preset": PRESET, "cell": "INV_X1", "status": out.status,
            "objective": out.objective, "metrics": out.metrics,
            "overrides": [f"{k}={v}" for k, v in cfg.get("overrides", {}).items()],
            "artifact_id": None, "artifacts": out.artifacts, "walltime": 0.1}


def result_of(p, eid):
    ev = [e for e in p.service.events(eid) if e.get("result")]
    assert len(ev) == 1
    return ev[0]


# ------------------------------------------------------------------- F9
def test_import_is_idempotent_and_tagged(plat, tmp_path):
    run = fake_run(tmp_path)
    eid = bridge.import_run(plat, run)
    assert bridge.import_run(plat, run) == eid
    assert bridge.import_run(plat, dict(run)) == eid
    ep = plat.service.episode(eid)
    assert ep["operator"] == "script" and ep["status"] != "open"
    assert {"experiment", "exp:exp-1"} <= set(ep["tags"])
    assert plat.db.one("SELECT COUNT(*) AS n FROM bridge_runs")["n"] == 1
    assert plat.db.one("SELECT COUNT(*) AS n FROM episodes WHERE operator='script'")["n"] == 1
    assert [r["run_id"] for r in bridge.list_runs(plat)] == ["run-1"]


def test_import_goes_through_the_same_verify_and_score_path(plat, tmp_path):
    ov = {"via_cost": 1}
    ext = bridge.import_run(plat, fake_run(tmp_path, overrides=ov))
    got = result_of(plat, ext)
    # The same config solved inside the platform.
    eid = plat.service.create_episode(task="t", config={"cell": "INV_X1", "preset": PRESET, "overrides": ov})["id"]
    want = plat.service.execute(eid, "solve_full", {})["result"]
    assert got["action"] == "solve_full"
    r = got["result"]
    assert r["status"] == want["status"] == "OPTIMAL"
    assert r["objective"] == want["objective"]                     # the score, not the solver objective
    assert r["metrics"]["solver_objective"] == want["solver_objective"]
    assert r["verifier"]["pass"] is want["verifier"]["pass"] is True
    assert set(r["verifier"]["checks"]) >= {"solver", "structure", "lvs", "rules_intact"}
    assert r["delta"] == {"baseline": True, "feasible": True}
    assert plat.service.episode(ext)["status"] == "success"
    assert got["config_after"]["overrides"] == ov


def test_a_run_without_layout_files_is_unverified_not_a_crash(plat):
    run = {"id": "run-x", "experiment_id": "exp-1", "preset": PRESET, "cell": "INV_X1", "status": "OPTIMAL",
           "objective": 1030.0, "overrides": {}, "artifact_id": None}
    eid = bridge.import_run(plat, run)
    r = result_of(plat, eid)["result"]
    assert r["verifier"]["pass"] is False
    assert plat.service.episode(eid)["status"] == "unverified"
    failed = {"id": "run-f", "experiment_id": "exp-1", "preset": PRESET, "cell": "INV_X1", "status": "failed",
              "objective": None, "overrides": [], "artifact_id": None, "output_dir": "/nonexistent"}
    assert plat.service.episode(bridge.import_run(plat, failed))["status"] == "abandoned"


def test_closing_fires_on_finish_and_ingest(plat, tmp_path):
    seen = []
    plat.service.on_finish.append(seen.append)
    eid = bridge.import_run(plat, fake_run(tmp_path))
    assert eid in seen
    assert plat.db.one("SELECT * FROM cases WHERE episode_id=?", (eid,)) is not None


def test_imported_runs_count_toward_best_known(plat, tmp_path):
    bridge.import_run(plat, fake_run(tmp_path, "run-a", overrides={"insert_num_db": 2}))
    bks = {(r["preset"], r["cell"]): r for r in bridge.best_known(plat)}
    assert bks[(PRESET, "INV_X1")]["score"] == 830.0
    assert bks[(PRESET, "INV_X1")]["source"] == "experiment"


# ------------------------------------------------------- dev zone -> platform
def test_an_exported_artifact_is_a_block_an_episode_can_mount(plat):
    blocks = {b["id"]: b for b in plat.blocks.list()}
    assert blocks["art_keep_rows"]["artifact_id"] == "art_1"
    eid = plat.service.create_episode(task="t", config={"cell": "INV_X1", "preset": PRESET})["id"]
    plat.service.execute(eid, "add_block", {"block_id": "art_keep_rows"})
    plat.service.execute(eid, "solve_full", {})
    cfg = plat.runner.calls[-1]
    assert [b.id for b in cfg.blocks] == ["art_keep_rows"]
    art = cfg.artifact()
    assert art["plugins"][0]["source"] == PLUGIN
    assert art["manifest"]["plugins"][0]["id"] == "art_keep_rows"


def test_an_experiment_run_on_an_artifact_carries_its_blocks(plat, tmp_path):
    run = {**fake_run(tmp_path, "run-art"), "artifact_id": "art_1", "artifact": ARTIFACT}
    eid = bridge.import_run(plat, run)
    ep = plat.service.episode(eid)
    assert "artifact:art_1" in ep["tags"]
    assert [b["id"] for b in ep["initial_config"]["blocks"]] == ["art_keep_rows"]
    # Without the artifact in the record, the block library supplies it.
    run2 = {**fake_run(tmp_path, "run-art2"), "artifact_id": "art_1"}
    ep2 = plat.service.episode(bridge.import_run(plat, run2))
    assert [b["id"] for b in ep2["initial_config"]["blocks"]] == ["art_keep_rows"]


# ------------------------------------------------------------------- F10
def test_backlog_collects_every_kind_of_gap(plat):
    svc, db = plat.service, plat.db
    for _ in range(2):
        eid = svc.create_episode(task="t", config={"cell": "DFF_X1", "preset": PRESET})["id"]
        svc.execute(eid, "relax_rule", {"rule_id": "placement.diffusion_alignment"})
        db.execute("INSERT INTO model_gaps (ts, episode_id, kind, detail) VALUES (?,?,?,?)",
                   (now(), eid, "lvs", "net ZN open"))
        svc.close(eid, "abandoned", "stuck")
    secret = svc.create_episode(task="t", config={"cell": "SECRET_X1", "preset": PRESET}, confidential=True)["id"]
    svc.execute(secret, "relax_rule", {"rule_id": "secret.rule"})
    svc.close(secret, "abandoned")
    svc.close(svc.create_episode(task="t", config={"cell": "SECRET_X1", "preset": PRESET},
                                 confidential=True)["id"], "abandoned")
    db.execute("INSERT INTO primitive_requests (primitive, spec_id, author, episode_id, created_at)"
               " VALUES ('same_track', 'x', 'local_model', NULL, ?)", (now(),))
    db.execute("INSERT INTO block_proofs (id, spec_id, builtin_id, preset, verdict, cells, created_at)"
               " VALUES ('pf1', 'my_spec', 'pin.mpo', ?, 'different', '[]', ?)", (PRESET, now()))
    db.execute("INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, harmful, status,"
               " evidence) VALUES ('pb-9999', ?, ?, 'dense', 'avoid more dummies', 'enable_dummy_slots(count=4)',"
               " 4, 'avoid', ?)", (now(), now(), dumps([])))

    items = bridge.devzone_backlog(plat)
    kinds = {i["kind"] for i in items}
    assert kinds >= {"relax_rule", "model_gap", "primitive", "compose_failure", "stuck_cell", "avoid"}
    for i in items:
        assert set(i) == {"id", "kind", "title", "detail", "episodes", "count", "suggestion"}
        assert i["suggestion"] and i["title"]
    relax = next(i for i in items if i["kind"] == "relax_rule")
    assert relax["count"] == 2 and "placement.diffusion_alignment" in relax["suggestion"]
    stuck = [i for i in items if i["kind"] == "stuck_cell"]
    assert [i["id"] for i in stuck] == [f"stuck_cell:{PRESET}/DFF_X1"]
    text = json.dumps(items, ensure_ascii=False)
    assert "SECRET_X1" not in text and "secret.rule" not in text and secret not in text


def test_a_cell_that_succeeded_once_is_not_stuck(plat):
    svc = plat.service
    for outcome in ("abandoned", "abandoned"):
        svc.close(svc.create_episode(task="t", config={"cell": "INV_X1", "preset": PRESET})["id"], outcome)
    eid = svc.create_episode(task="t", config={"cell": "INV_X1", "preset": PRESET})["id"]
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success", "summary": "ok"})
    assert not [i for i in bridge.devzone_backlog(plat) if i["kind"] == "stuck_cell"]


# ------------------------------------------------------------- endpoints
class FakeExperiments:
    def __init__(self, runs):
        self.runs = runs

    def run(self, run_id):
        r = self.runs.get(run_id)
        return None if r is None else {"_id": run_id, **r}

    def bridge_record(self, run):
        return {**run, "id": run["_id"]}


def test_endpoints(plat, tmp_path):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = plat
    done = {**fake_run(tmp_path, "run-ok"), "status": "done", "solver_status": "OPTIMAL"}
    done["status"] = "done"
    app.state.experiments = FakeExperiments({"run-ok": {**done, "status": "done"},
                                             "run-busy": {"status": "running", "cell": "INV_X1"}})
    c = TestClient(app)
    first = c.post("/api/platform/bridge/import-run/run-ok").json()
    assert first["imported"] is True and first["episode_id"].startswith("ep_")
    again = c.post("/api/platform/bridge/import-run/run-ok").json()
    assert again == {"episode_id": first["episode_id"], "imported": False}
    assert c.post("/api/platform/bridge/import-run/run-busy").status_code == 409
    assert c.post("/api/platform/bridge/import-run/nope").status_code == 404
    runs = c.get("/api/platform/bridge/runs").json()["runs"]
    assert runs[0]["run_id"] == "run-ok" and runs[0]["episode_status"] != "open"
    assert isinstance(c.get("/api/platform/devzone/backlog").json()["items"], list)
    assert isinstance(c.get("/api/platform/bridge/best-known").json()["best_known"], list)
