"""Implicit brain (docs/flywheel-design.md F5, F6): the promotion gate,
inference from the active version, the retrain trigger, the prediction log
and calibration, the endpoints, and the migration of an old database.

The FakeRunner (conftest) makes effects exact: objective = 1000 + 10*via_cost
- 100*insert_num_db, INFEASIBLE when metal_cost > 5. One seeded database is
built per module; each test works on its own copy.
"""

from __future__ import annotations

import random
import sqlite3
import threading

import joblib
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform import promotions
from cellgen_platform.agent import LocalAgent
from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.db import Database, now
from cellgen_platform.platform import Platform
from cellgen_platform.predictor import ACTION_NAMES, EffectPredictor, build_samples, count_samples
from tests.conftest import FakeRunner

VIA = [1, 2, 4, 6, 8, 10]


def _platform(root):
    s = Settings(data_dir=root / "data", engine_src=REPO_ROOT / "engine")
    s.predictor_min_samples = 8
    s.playbook_threshold = 2
    return Platform(s, runner=FakeRunner(root / "runs"))


def _episode(svc, rng, moves=5):
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {})
    for _ in range(moves):
        r = rng.random()
        if r < 0.55:
            svc.execute(eid, "set_objective_weights", {"via_cost": rng.choice(VIA)})
        elif r < 0.8:
            svc.execute(eid, "enable_dummy_slots", {"count": rng.choice([0, 1, 2])})
        else:  # a move that loses feasibility, then its undo
            svc.execute(eid, "set_objective_weights", {"metal_cost": 6})
            svc.execute(eid, "solve_full", {})
            svc.execute(eid, "set_objective_weights", {"metal_cost": 1})
        svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success"})
    return eid


def _simple_episode(svc):
    """Two samples: via_cost 1 helps, via_cost 8 hurts."""
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    for action, params in (("solve_full", {}), ("set_objective_weights", {"via_cost": 1}), ("solve_full", {}),
                           ("set_objective_weights", {"via_cost": 8}), ("solve_full", {})):
        svc.execute(eid, action, params)
    svc.execute(eid, "finish", {"outcome": "success"})
    return eid


def _shuffled(samples, held, seed=0):
    """Training-fold labels permuted across samples; the held-out labels stay true."""
    fit = [i for i, s in enumerate(samples) if s["episode"] not in held]
    labels = [(samples[i]["feasible"], samples[i]["rel"]) for i in fit]
    random.Random(seed).shuffle(labels)
    out = [dict(s) for s in samples]
    for i, (f, r) in zip(fit, labels):
        out[i]["feasible"], out[i]["rel"] = f, r
    return out


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    root = tmp_path_factory.mktemp("seeded")
    p = _platform(root)
    rng = random.Random(7)
    return root, [_episode(p.service, rng) for _ in range(20)]


@pytest.fixture
def plat(seeded, tmp_path):
    """A platform on a copy of the seeded database; every 4th episode is held out."""
    root, ids = seeded
    (tmp_path / "data").mkdir()
    src = sqlite3.connect(root / "data" / "episodes.sqlite")
    dst = sqlite3.connect(tmp_path / "data" / "episodes.sqlite")
    src.backup(dst)
    dst.close()
    src.close()
    p = _platform(tmp_path)
    held = set(ids[::4])
    p.predictor._holdout = lambda eid: eid in held
    return p, ids, held


def _client(p):
    from cellgen_platform.router import router

    app = FastAPI()
    app.include_router(router)
    app.state.platform = p
    return TestClient(app)


# ------------------------------------------------------------------ gate
def test_gate_promotes_a_better_candidate_and_rejects_a_worse_one(plat):
    p, ids, held = plat
    pred = p.predictor
    true = build_samples(p.service)
    assert len(true) > 60 and any(not s["feasible"] for s in true)

    v1 = pred.train(samples=_shuffled(true, held))          # nothing active yet: promoted unseen
    assert v1["trained"] and v1["version"] == 1 and v1["status"] == "active"
    assert "first version" in v1["reason"]

    v2 = pred.train(samples=true)                           # real labels: better on held-out episodes
    assert v2["status"] == "active", v2["reason"]
    cand, act = v2["metrics"]["candidate"], v2["metrics"]["active"]
    assert cand["pairwise_rank_acc"] > act["pairwise_rank_acc"] and cand["brier"] < act["brier"]
    assert v2["metrics"]["holdout"]["episodes"] == len(held)

    v3 = pred.train(samples=_shuffled(true, held, seed=1))  # noise again: rejected
    assert v3["status"] == "rejected" and "worse than v2" in v3["reason"]

    status = {v["version"]: v["status"] for v in pred.info()["versions"]}
    assert status == {1: "retired", 2: "active", 3: "rejected"}
    decisions = [(r["subject"], r["decision"]) for r in reversed(promotions.recent(p.db, "predictor"))]
    assert decisions == [("1", "promoted"), ("2", "promoted"), ("1", "retired"), ("3", "rejected")]
    v = {r["version"]: r for r in pred.info()["versions"]}
    assert v[2]["promoted_at"] and v[3]["promoted_at"] is None and v[3]["eval"]["split"] == "sha256/0.2"


def test_a_version_from_before_the_split_is_compared_fairly(plat):
    p, ids, held = plat
    pred = p.predictor
    true = build_samples(p.service)
    pred.train(samples=_shuffled(true, held))
    # v1 now looks like a pre-gate version: no split recorded, older than every episode.
    p.db.execute("UPDATE predictor_versions SET eval=NULL, created_at=0 WHERE version=1")
    v2 = pred.train(samples=true)
    assert v2["status"] == "active" and "newer than v1" in v2["metrics"]["compared_on"]
    # v2 has already seen the exam: what it learned from is refit without the held-out episodes.
    p.db.execute("UPDATE predictor_versions SET eval=NULL, metrics='{\"pairwise_rank_acc\": 1.0}', created_at=?"
                 " WHERE version=2", (now(),))
    v3 = pred.train(samples=_shuffled(true, held))
    ev = v3["metrics"]
    assert v3["status"] == "rejected" and "refit without it" in ev["compared_on"]
    assert ev["active"]["n"] == ev["candidate"]["n"] == ev["holdout"]["samples"]    # the same exam for both
    assert "active_as_is" in ev and ev["active"]["pairwise_rank_acc"] != 1.0        # not its recorded score
    # The same data on the same exam is a tie, not a loss (0.379 used to meet v7's own 0.811).
    v4 = pred.train(samples=true)
    assert v4["status"] == "active" and v4["metrics"]["candidate"] == v4["metrics"]["active"], v4["reason"]


def test_a_tie_below_a_coin_toss_is_not_promoted(plat):
    p, ids, held = plat
    pred = p.predictor
    true = build_samples(p.service)
    flipped = [dict(s) for s in true]                       # learns the opposite of what is true
    for s in flipped:
        if s["episode"] not in held and s["rel"] is not None:
            s["rel"] = -s["rel"]
    v1 = pred.train(samples=flipped)
    assert v1["status"] == "active" and v1["pairwise_rank_acc"] < 0.5      # the first: nothing better yet
    v2 = pred.train(samples=flipped)
    assert v2["status"] == "rejected" and "coin toss" in v2["reason"] and v2["active_version"] == 1
    assert pred.train(samples=true)["status"] == "active"


def test_inference_reads_the_active_version_not_the_newest(plat):
    p, ids, held = plat
    pred, svc = p.predictor, p.service
    true = build_samples(svc)
    pred.train(samples=true)                                 # v1 active
    assert pred.train(samples=_shuffled(true, held))["status"] == "rejected"   # v2, newest
    st = svc.state(ids[0])
    ranking = pred.rank(st)
    assert {r["source"] for r in ranking} == {"model-v1"} and {r["version"] for r in ranking} == {1}
    assert EffectPredictor(p.db, p.settings.models_dir, 8).active_version == 1     # after a restart too

    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {})
    assert svc.execute(eid, "predict_effects", {})["response"]["version"] == 1

    out = pred.promote(2)                                    # a person overrides the gate
    assert out["status"] == "active" and out["previous_active"] == 1 and pred.active_version == 2
    assert pred.rank(st)[0]["version"] == 2
    rec = promotions.recent(p.db, "predictor", subject="2")[0]
    assert rec["decision"] == "promoted" and rec["reason"] == "manual"
    # A promotion made by another process (night queue) is picked up without a restart.
    EffectPredictor(p.db, p.settings.models_dir, 8).promote(1)
    assert pred.rank(st)[0]["version"] == 1
    with pytest.raises(KeyError):
        pred.promote(99)


def test_concurrent_training_is_serialized(plat):
    p, ids, held = plat
    pred = p.predictor
    true = build_samples(p.service)
    outs = []
    threads = [threading.Thread(target=lambda: outs.append(pred.train(samples=true))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(o["version"] for o in outs) == [1, 2]
    assert [v["status"] for v in pred.info()["versions"]].count("active") == 1


# --------------------------------------------------------------- retrain
def test_maybe_retrain_waits_for_enough_new_samples(tmp_path):
    p = _platform(tmp_path)
    pred, svc = p.predictor, p.service
    assert pred.retrain_every == p.settings.predictor_retrain_every == 20
    eids = [_simple_episode(svc) for _ in range(3)]
    pred._holdout = lambda eid: eid == eids[0]
    assert count_samples(p.db) == len(build_samples(svc)) == 6
    assert pred.maybe_retrain() is None                     # cold start: 6 of 8 samples
    ranked = pred.rank(svc.state(eids[1]), candidates=[("set_objective_weights", {"via_cost": 8}),
                                                       ("set_objective_weights", {"via_cost": 1})])
    # ... but the agent already ranks by empirical means (a candidate's params match the stored event's)
    assert ranked[0]["params"] == {"via_cost": 1} and ranked[0]["source"].startswith("empirical")
    assert ranked[0]["version"] is None

    _simple_episode(svc)
    first = pred.maybe_retrain()                            # 8 samples, no version yet
    assert first["version"] == 1 and first["status"] == "active" and set(first) == {
        "version", "status", "reason", "metrics"}
    assert pred.maybe_retrain() is None and pred.maybe_retrain(min_new=1) is None

    for _ in range(2):
        _simple_episode(svc)                                # 4 new samples
    assert pred.retrain_status()["new"] == 4
    assert pred.maybe_retrain() is None and pred.maybe_retrain(min_new=5) is None
    second = pred.maybe_retrain(min_new=4)
    assert second["version"] == 2 and second["status"] in ("active", "rejected")
    # Counted from the newest run, whatever the gate said: no retraining on the same data.
    assert pred.retrain_status(min_new=1)["new"] == 0 and pred.maybe_retrain(min_new=1) is None


# ------------------------------------------------------- log and calibration
def test_log_shown_and_calibration(plat):
    p, ids, held = plat
    pred, svc = p.predictor, p.service
    pred.train()
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {}, operator="local_model")

    def shown(turn):
        ranking = [r for r in pred.rank(svc.state(eid)) if r["score"] is not None][:4]
        assert pred.log_shown(eid, turn, ranking) == len(ranking) > 1
        return ranking

    top = shown(1)[0]                                       # the agent takes the top suggestion
    assert pred.log_shown(eid, 1, [top]) == 0               # the same brief twice is one record
    out = svc.execute(eid, top["action"], top["params"], operator="local_model")
    if not A.REGISTRY[top["action"]].solves:
        out = svc.execute(eid, "solve_full", {}, operator="local_model")
    realized = out["result"]["delta"]["objective_rel"]

    shown(3)                                                # then something it was not shown
    svc.execute(eid, "set_objective_weights", {"via_cost": 5}, operator="local_model")
    svc.execute(eid, "query_state", {}, operator="local_model")
    svc.execute(eid, "solve_full", {}, operator="local_model")

    shown(5)                                                # still deciding
    cal = pred.calibration()
    v = cal["per_version"]["1"]
    assert (v["turns"], v["pending"], v["moved"], v["n"]) == (3, 1, 2, 1)
    assert v["followed_rate"] == 0.5 and v["in_shown_rate"] == 0.5 and v["sign_accuracy"] in (0.0, 1.0)
    assert v["mae"] == pytest.approx(abs(top["expected_rel_delta"] - realized), abs=2e-4)
    turns = {t["turn"]: t for t in cal["recent"]}
    assert turns[1]["followed"] is True and turns[1]["realized"] == realized
    assert turns[3]["followed"] is False and "via_cost\": 5" in turns[3]["taken"]
    assert turns[5]["outcome"] == "pending"

    svc.execute(eid, "finish", {"outcome": "success"}, operator="local_model")
    cal = pred.calibration()
    assert cal["per_version"]["1"]["pending"] == 0 and cal["per_version"]["1"]["moved"] == 2
    assert {t["turn"]: t["outcome"] for t in cal["recent"]}[5] == "finished"


def test_the_agent_brief_logs_what_it_showed(plat):
    p, ids, held = plat
    pred, svc = p.predictor, p.service
    pred.train()
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {}, operator="local_model")
    text = LocalAgent(svc, None, pred, None, use_explicit=False, epsilon=0.0).brief(eid)
    assert "Effect predictor" in text and "model-v1" in text
    rows = p.db.query("SELECT * FROM prediction_log WHERE episode_id=? ORDER BY pos", (eid,))
    assert rows and {r["turn"] for r in rows} == {1} and {r["version"] for r in rows} == {1}
    assert rows[0]["pos"] == 0 and rows[0]["chain"] and rows[0]["predicted"] is not None


# --------------------------------------------------------------- endpoints
def test_endpoints(plat):
    p, ids, held = plat
    c = _client(p)
    r = c.post("/api/platform/predictor/train").json()
    assert r["trained"] and r["version"] == 1 and r["status"] == "active" and r["reason"] and r["metrics"]
    assert {"samples", "pairwise_rank_acc", "rel_mae"} <= set(r)          # what the UI already reads
    info = c.get("/api/platform/predictor").json()
    assert info["active_version"] == 1 and info["min_samples"] == 8 and info["active"]["version"] == 1
    row = info["versions"][0]
    assert {"version", "samples", "metrics", "status", "eval", "promoted_at", "active"} <= set(row)
    assert row["status"] == "active" and row["eval"]["candidate"]["n"] > 0 and info["retrain"]["due"] is False

    assert p.predictor.train(samples=_shuffled(build_samples(p.service), held))["status"] == "rejected"
    r = c.post("/api/platform/predictor/promote/2").json()
    assert r["version"] == 2 and r["status"] == "active" and r["reason"] == "manual"
    assert c.post("/api/platform/predictor/promote/99").status_code == 404
    assert c.get("/api/platform/predictor").json()["active_version"] == 2
    assert c.get(f"/api/platform/predictor/rank/{ids[0]}").json()["version"] == 2

    eid = c.post("/api/platform/episodes", json={"task": "t", "config": {"cell": "INV_X1"}}).json()["id"]
    c.post(f"/api/platform/episodes/{eid}/actions", json={"action": "solve_full"})
    out = c.post(f"/api/platform/episodes/{eid}/actions", json={"action": "predict_effects"}).json()
    assert out["response"]["version"] == 2 and out["response"]["ranking"][0]["version"] == 2

    cal = c.get("/api/platform/predictor/calibration").json()
    assert {"per_version", "recent", "all"} <= set(cal)
    st = c.get("/api/platform/predictor/retrain", params={"min_new": 0}).json()
    assert st["due"] is True and st["last_version"] == 2


# --------------------------------------------------------------- migration
def test_migration_gives_old_versions_a_status_once(tmp_path):
    db = Database(tmp_path / "old.sqlite")             # db.py's table: no status, eval, promoted_at
    assert "status" not in {r["name"] for r in db.query("PRAGMA table_info(predictor_versions)")}
    models = tmp_path / "models"
    models.mkdir()
    bundle = {"clf": None, "reg": None, "fallback": {}, "feature_version": F.VERSION,
              "action_names": ACTION_NAMES}
    for v in (1, 2, 3):
        joblib.dump(bundle, models / f"predictor-v{v}.joblib")
        db.execute("INSERT INTO predictor_versions (version, created_at, samples, metrics, path)"
                   " VALUES (?,?,?,?,?)", (v, now() - 100 + v, 10 * v, "{}", str(models / f"predictor-v{v}.joblib")))
    pred = EffectPredictor(db, models, 8)
    info = pred.info()
    assert info["active_version"] == 3
    assert {r["version"]: (r["status"], r["pool_samples"]) for r in info["versions"]} == {
        3: ("active", 30), 2: ("retired", 20), 1: ("retired", 10)}
    assert info["active"]["promoted_at"] is not None
    assert promotions.recent(db, "predictor")[0]["reason"].startswith("migration")

    pred.promote(1)                                     # decided after the migration ...
    again = EffectPredictor(db, models, 8)              # ... survives the next start
    assert again.active_version == 1
    assert sum(r["reason"].startswith("migration") for r in promotions.recent(db, "predictor")) == 1


def test_migration_of_an_empty_table(tmp_path):
    db = Database(tmp_path / "empty.sqlite")
    pred = EffectPredictor(db, tmp_path / "models", 8)
    assert pred.active_version is None and pred.info()["versions"] == []
    assert promotions.recent(db, "predictor") == []
    assert pred.rank({"last_result": {"status": "OPTIMAL"}, "vector": [0.0] * len(F.VECTOR_FIELDS)})
