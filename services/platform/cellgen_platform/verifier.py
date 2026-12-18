"""The independent verifier: the final judge of whether a step succeeded.

The CP-SAT model is an abstraction of the process and will miss real rules,
so success is never taken from the objective value. The verifier runs checks
that do not trust the model's own bookkeeping:

* ``solver``      -- did CP-SAT return a solution at all (OPTIMAL / FEASIBLE)?
* ``routed``      -- present only for a placement-only solve, and always a
                     failure: a placement is a step towards a layout, not a
                     layout. It is not a model gap either -- nothing was
                     supposed to be routed.
* ``structure``   -- re-derived from the ``.res`` geometry, not from CP-SAT:
                     every net with pins is routed, every segment is axis-
                     aligned or a via, nothing is outside the cell, the top
                     layer is within the stack, no two nets share a grid edge.
* ``drc``         -- KLayout DRC against a process deck, when one is configured
                     (``CELLGEN_DRC_DECK``) and a GDS exists. Reported as
                     ``not_configured`` otherwise -- never as a pass.

A structural failure on a solution CP-SAT called feasible is a *model gap*:
a rule the constraint model did not encode. Those are recorded for the
development zone to turn into new constraint blocks.
"""

from __future__ import annotations

import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

SOLVED = {"OPTIMAL", "FEASIBLE"}
VERSION = 1


def verify(status: str, layout: dict | None, artifacts: dict | None = None,
           drc_deck: str = "", unreplaced_rules: list[str] | None = None,
           routed: bool = True) -> dict:
    checks: dict[str, dict] = {}
    checks["solver"] = {"pass": status in SOLVED, "status": status}
    if not routed:
        checks["routed"] = {"pass": False, "reason": "placement only: nothing routed yet; "
                            "route_with_placement routes this placement"}
    # A layout solved with a design rule switched off proves nothing about the
    # real rules, unless the rule was replaced by a block proven equivalent.
    if unreplaced_rules:
        checks["rules_intact"] = {"pass": False, "relaxed": sorted(unreplaced_rules)}
    else:
        checks["rules_intact"] = {"pass": True}

    if layout is not None and status in SOLVED:
        checks["structure"] = structure_check(layout, require_routing=routed)
    else:
        checks["structure"] = {"pass": None, "reason": "no layout"}

    checks["drc"] = drc_check((artifacts or {}).get("gds"), drc_deck)

    decided = [c["pass"] for c in checks.values() if c.get("pass") is not None]
    passed = bool(decided) and all(decided)
    gaps = []
    if checks["solver"]["pass"] and checks["structure"].get("pass") is False:
        gaps = [{"kind": "structure", "detail": v} for v in checks["structure"]["violations"]]
    return {"version": VERSION, "pass": passed, "checks": checks, "model_gaps": gaps}


def structure_check(layout: dict, require_routing: bool = True) -> dict:
    violations: list[str] = []
    tech = layout.get("tech", {})
    segments = layout.get("segments", [])
    placement = layout.get("placement", [])

    # Nets that touch a transistor terminal must appear in the routing (power
    # nets are excluded: they connect through rails, not routed wires).
    power = {"VDD", "VSS", "VDDA", "VSSA", "-1"}
    terminal_nets = {p[k] for p in placement for k in ("src_net", "drn_net", "gate_net")} - power
    routed = {s["net"] for s in segments}
    pins = set(layout.get("pins", []))
    if require_routing:
        for net in sorted((terminal_nets & pins) - routed):
            violations.append(f"pin net {net} has no routing")

    width = max([p["x"] + p["width"] for p in placement] or [0])
    max_layer = 0
    edges: dict[tuple, set] = defaultdict(set)
    for s in segments:
        (la, ra, ca), (lb, rb, cb) = s["a"], s["b"]
        max_layer = max(max_layer, la, lb)
        if la == lb and ra != rb and ca != cb:
            violations.append(f"net {s['net']}: diagonal segment {s['a']}->{s['b']}")
        if la != lb and (ra != rb or ca != cb):
            violations.append(f"net {s['net']}: via with lateral offset {s['a']}->{s['b']}")
        for c in (ca, cb):
            if width and (c < 0 or c > width + float(tech.get("CPP", 0) or 0)):
                violations.append(f"net {s['net']}: column {c} outside cell width {width}")
        key = tuple(sorted([tuple(s["a"]), tuple(s["b"])]))
        edges[key].add(s["net"])
    for key, nets in edges.items():
        if len(nets) > 1:
            violations.append(f"short: nets {sorted(nets)} share edge {list(key)}")

    stack = int(tech.get("TOP_LAYER", 0) or 0)
    if stack and max_layer > stack:
        violations.append(f"uses layer M{max_layer} above top layer M{stack}")

    return {"pass": not violations, "violations": violations[:50],
            "checked": {"segments": len(segments), "nets": len(routed)}}


def drc_check(gds: str | None, deck: str) -> dict:
    if not deck:
        return {"pass": None, "state": "not_configured",
                "reason": "set CELLGEN_DRC_DECK to a KLayout .lydrc deck"}
    if not gds or not Path(gds).is_file():
        return {"pass": None, "state": "no_gds", "reason": "engine produced no GDS for this run"}
    klayout = shutil.which("klayout") or shutil.which("klayout_app")
    if not klayout:
        return {"pass": None, "state": "no_klayout", "reason": "klayout binary not on PATH"}
    report = Path(gds).with_suffix(".lyrdb")
    proc = subprocess.run([klayout, "-b", "-r", deck, "-rd", f"input={gds}", "-rd", f"report={report}"],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        return {"pass": False, "state": "error", "reason": proc.stderr[-500:]}
    count = _count_rdb_items(report)
    return {"pass": count == 0, "state": "ran", "violations": count, "report": str(report)}


def _count_rdb_items(path: Path) -> int:
    if not path.is_file():
        return 0
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.count("<item>")
