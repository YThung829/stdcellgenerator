"""Fixtures: a platform on a temp directory with a fake, deterministic solver.

The fake solver produces a real-format ``.res`` whose objective depends on the
model config, so action -> delta -> playbook -> predictor can be tested in
milliseconds. ``test_engine_e2e.py`` covers the real engine.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.modelconfig import ModelConfig
from cellgen_platform.platform import Platform
from cellgen_platform.runner import SolveOutcome
from cellgen_platform.layout import parse_res

RES = """** Objective value: {obj}
** CPP cost (col idx): 1

** Placement Result **
Name      X     Y  Flip  Width  Height  SrcCol  SrcNet  DrnCol  DrnNet  GCol  GNet  Model
-----------------------------------------------------------------------------------------
MM0S0  45.0   0.0    NF   90.0    48.0    45.0      ZN      -1     VSS  90.0     I   NMOS
MM1S0  45.0  96.0    {flip}   90.0    48.0    45.0      ZN      -1     VDD  90.0     I   PMOS

** Cell Information **
IO Pins
----------------------
I ZN

** Routing Result **
MET  ROW  COL  NET      MET  ROW  COL  NET
------------------------------------------
0      0   45   ZN  =>  1      0   45   ZN
1      0   45   ZN  =>  1      0   90   ZN
1     48   90    I  =>  1     48  120    I
1     48  120    I  =>  2     48  120    I
2      0  120    I  =>  2    144  120    I

** Technology Parameters **
Name                               Value
------------------------------------------
CPP                                 45.0
"""

VAR = """Debugging variable information:
1    MM0S0_x
0    MM0S0_y
0    MM0S0_flip
1    MM1S0_x
2    MM1S0_y
0    MM1S0_flip
"""


class FakeRunner:
    """Objective = 1000 + 10*via_cost - 100*insert_num_db; infeasible if metal_cost > 5."""

    def __init__(self, root: Path):
        self.root = root
        self.calls: list[ModelConfig] = []

    def solve(self, config: ModelConfig, on_log=None, run_id=None) -> SolveOutcome:
        self.calls.append(config)
        n = len(self.calls)
        d = self.root / f"run{n}"
        d.mkdir(parents=True, exist_ok=True)
        ov = config.overrides
        if ov.get("metal_cost", 1) > 5:
            return SolveOutcome(run_id=f"r{n}", status="INFEASIBLE", ok=False, objective=None, walltime=0.1,
                                error="infeasible")
        obj = 1000 + 10 * ov.get("via_cost", 3) - 100 * ov.get("insert_num_db", 0)
        flip = "F" if any(len(v) > 2 and v[2] for v in config.pinned.values()) else "NF"
        res = d / "c.res"
        res.write_text(RES.format(obj=float(obj), flip=flip), encoding="utf-8")
        var = d / "c.var"
        var.write_text(VAR, encoding="utf-8")
        layout = parse_res(res.read_text(encoding="utf-8"))
        if not config.enable_routing:
            # Placement-only, like the engine: cheaper objective, no wires.
            obj -= 50
            layout["segments"] = []
        return SolveOutcome(run_id=f"r{n}", status="OPTIMAL", ok=True, objective=float(obj), walltime=0.1,
                            metrics={"solve_seconds": 0.1}, artifacts={"res": str(res), "var": str(var)},
                            layout=layout)

    def cancel(self, run_id):
        return False


@pytest.fixture
def platform(tmp_path):
    s = Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine")
    s.predictor_min_samples = 8
    s.playbook_threshold = 2
    runner = FakeRunner(tmp_path / "runs")
    return Platform(s, runner=runner)


@pytest.fixture
def svc(platform):
    return platform.service
