"""One end-to-end run against the real engine: the smallest cell, all layers."""

import pytest

from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.platform import Platform


def test_real_engine_episode(tmp_path):
    s = Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine")
    p = Platform(s)
    svc = p.service
    eid = svc.create_episode(task="e2e", config={"cell": "INV_X1", "time_limit": 60})["id"]
    first = svc.execute(eid, "solve_full", {})["result"]
    assert first["status"] in ("OPTIMAL", "FEASIBLE"), first["error"]
    assert first["verifier"]["pass"], first["verifier"]
    second = svc.execute(eid, "route_with_placement", {})["result"]
    assert second["status"] in ("OPTIMAL", "FEASIBLE"), second["error"]
    svc.execute(eid, "finish", {"outcome": "success", "summary": "e2e"})
    assert svc.episode(eid)["status"] == "success"
    assert p.db.one("SELECT COUNT(*) AS n FROM cases")["n"] == 1


def test_cost_weights_reach_the_engine(tmp_path):
    """FinFET once ignored via_cost: every weight action was a silent no-op."""
    p = Platform(Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine"))
    svc = p.service
    eid = svc.create_episode(task="weights", config={"cell": "NAND2_X1", "time_limit": 60})["id"]
    base = svc.execute(eid, "solve_full", {})["result"]["objective"]
    svc.execute(eid, "set_objective_weights", {"via_cost": 1})
    cheap = svc.execute(eid, "route_with_placement", {})["result"]
    # The knob reaches the solver ...
    assert cheap["solver_objective"] < base, (base, cheap)
    # ... but cannot grade itself: re-costed at reference via cost the layout is no better.
    assert cheap["objective"] >= base, (base, cheap)
    assert cheap["metrics"]["score_exact"]


def test_placement_only_is_fast_and_legal(tmp_path):
    """FinFET ignored enable_routing (placement-only built the whole router);
    then, skipping routing, it also dropped gate-sharing legality and OAI22's
    'optimal placement' could not be routed. Both fixed."""
    p = Platform(Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine"))
    svc = p.service
    eid = svc.create_episode(task="two-stage", config={"cell": "OAI22_X1", "time_limit": 60})["id"]
    # Several placements are optimal, some of them cannot be routed, and which one a multi-threaded
    # solve returns varies: another seed is the normal next move. Illegal placements never route.
    for seed in range(4):
        plc = svc.execute(eid, "solve_placement_only", {"seed": seed})["result"]
        assert plc["status"] == "OPTIMAL" and plc["walltime"] < 30
        routed = svc.execute(eid, "route_with_placement", {})["result"]
        if routed["status"] in ("OPTIMAL", "FEASIBLE"):
            break
    assert routed["status"] in ("OPTIMAL", "FEASIBLE"), routed["error"]
    assert routed["verifier"]["pass"]
