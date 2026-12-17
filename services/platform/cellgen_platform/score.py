"""The platform's quality score: a number the knobs cannot move.

The CP-SAT objective is ``fixed terms + sum(edge cost x used edge)``, and the
edge costs are themselves knobs (``metal_cost``, ``via_cost``,
``virtual_edge_cost``). Judging a step by the solver's own objective would let
an agent "improve" by making vias cheap. So every solve is also scored under
the architecture's *reference* costs:

    score = solver objective - sum(used cost of each routed edge)
                             + sum(reference cost of each routed edge)

The routed edges come from the ``.var`` file (``edge_(l,r,c)_(l,r,c)`` = 1).
With default costs the score equals the objective exactly.

CFET's BPC<->M0 long vias cannot be told apart from ordinary vias without the
engine's layer table, so a CFET solve with changed *via* costs has no exact
score (``None``): an honest gap rather than a wrong number.
"""

from __future__ import annotations

import re
from pathlib import Path

_EDGE = re.compile(r"^\s*1\s+edge_\((\d+),\s*(\d+),\s*(\d+)\)_\((\d+),\s*(\d+),\s*(\d+)\)", re.MULTILINE)

# Reference (default) cost model per architecture: (wire, via, long/virtual).
REFERENCE = {
    "FinFET": {"metal_cost": 1, "via_cost": 5, "virtual_edge_cost": None},
    "CFET": {"metal_cost": 1, "via_cost": 5, "virtual_edge_cost": 20},
    "QFET": {"metal_cost": 1, "via_cost": 3, "virtual_edge_cost": 5},
}
KNOBS = ("metal_cost", "via_cost", "virtual_edge_cost")


def architecture(preset: str) -> str | None:
    head = (preset or "").split("_", 1)[0]
    return head if head in REFERENCE else None


def edge_counts(var_text: str) -> dict[str, int]:
    """Routed edges by kind: same layer, adjacent layers, farther apart."""
    out = {"wire": 0, "via": 0, "far": 0}
    for m in _EDGE.finditer(var_text):
        dz = abs(int(m.group(1)) - int(m.group(4)))
        out["wire" if dz == 0 else "via" if dz == 1 else "far"] += 1
    return out


def _costs(arch: str, overrides: dict) -> dict:
    ref = REFERENCE[arch]
    used = {k: (overrides.get(k) if overrides.get(k) is not None else ref[k]) for k in KNOBS}
    if arch == "CFET" and overrides.get("virtual_edge_cost") is None and overrides.get("via_cost") is not None:
        used["virtual_edge_cost"] = 4 * used["via_cost"]  # the engine's rule
    return used


def _routing_cost(arch: str, counts: dict, c: dict) -> int:
    if arch == "FinFET":
        return counts["wire"] * c["metal_cost"] + (counts["via"] + counts["far"]) * c["via_cost"]
    if arch == "QFET":
        return counts["wire"] * c["metal_cost"] + counts["via"] * c["via_cost"] + counts["far"] * c["virtual_edge_cost"]
    raise ValueError(arch)


def score(preset: str, overrides: dict, solver_objective: float | None, var_path) -> dict:
    """``{"score", "exact", "edges"}``; score is None when it cannot be computed honestly."""
    if solver_objective is None:
        return {"score": None, "exact": False, "edges": None}
    arch = architecture(preset)
    changed = {k for k in KNOBS if overrides.get(k) is not None}
    if not changed or arch is None:
        # Reference costs in force (or an unknown architecture): the objective is the score.
        return {"score": solver_objective, "exact": arch is not None or not changed, "edges": None}
    try:
        counts = edge_counts(Path(var_path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, TypeError):
        return {"score": None, "exact": False, "edges": None}
    used, ref = _costs(arch, overrides), REFERENCE[arch]
    if arch == "CFET":
        if changed & {"via_cost", "virtual_edge_cost"}:
            return {"score": None, "exact": False, "edges": counts}
        # Only the wire cost changed: wire edges are identifiable.
        s = solver_objective - counts["wire"] * used["metal_cost"] + counts["wire"] * ref["metal_cost"]
        return {"score": float(s), "exact": True, "edges": counts}
    s = solver_objective - _routing_cost(arch, counts, used) + _routing_cost(arch, counts, ref)
    return {"score": float(s), "exact": True, "edges": counts}
