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
