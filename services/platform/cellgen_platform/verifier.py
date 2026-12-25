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
           routed: bool = True, family: str | None = None) -> dict:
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
    elif status in SOLVED:
        # "Solved" with nothing to look at is not a verified layout.
        checks["structure"] = {"pass": False, "violations": ["the solve reports a solution but has no layout"]}
    else:
        checks["structure"] = {"pass": None, "reason": "no layout"}

    if layout is not None and status in SOLVED and routed:
        checks["lvs"] = lvs_check(layout, family)
    else:
        checks["lvs"] = {"pass": None, "reason": "nothing routed to compare"}

    checks["drc"] = drc_check((artifacts or {}).get("gds"), drc_deck)

    decided = [c["pass"] for c in checks.values() if c.get("pass") is not None]
    passed = bool(decided) and all(decided)
    gaps = []
    if checks["solver"]["pass"] and checks["structure"].get("pass") is False:
        gaps = [{"kind": "structure", "detail": v} for v in checks["structure"]["violations"]]
    if checks["solver"]["pass"] and checks["lvs"].get("pass") is False:
        # The solver called it a legal layout; the netlist says it is not.
        gaps += [{"kind": "lvs", "detail": v} for v in checks["lvs"]["violations"]]
    return {"version": VERSION, "pass": passed, "checks": checks, "model_gaps": gaps}


def structure_check(layout: dict, require_routing: bool = True) -> dict:
    violations: list[str] = []
    tech = layout.get("tech", {})
    segments = layout.get("segments", [])
    placement = layout.get("placement", [])
    if not placement:
        violations.append("the layout has no placed transistors")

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


POWER_NETS = {"VDD", "VSS", "VDDA", "VSSA", "-1"}
LVS_FAMILIES = {"FinFET", "CFET", "QFET"}


def _terminal_layer(t: dict, family: str, layer_names: list[str]) -> int | None:
    """Routing layer a transistor's terminals sit on, per family.

    FinFET: every device on z=0 (PC). CFET: NMOS on the bottom tier (BPC, z=0),
    PMOS stacked above it (PC, z=1). QFET: the placement's tier column names the
    layer (BPC1 or PC1)."""
    if family == "FinFET":
        return 0
    if family == "CFET":
        return 0 if str(t.get("model", "")).upper() == "NMOS" else 1
    if family == "QFET":
        tier = t.get("tier")
        if tier and tier in layer_names:
            return layer_names.index(tier)
    return None


def lvs_check(layout: dict, family: str | None) -> dict:
    """Logical LVS: rebuild connectivity from the layout's geometry and compare it with the netlist.

    The net names written on the wires are ignored. Every point a wire passes
    through is connected to it, wires that meet connect, and each transistor
    terminal is attached by position. Then every signal net must come out as
    one piece (no open), no piece may join two nets (no short), and no power
    terminal may touch a signal net.

    Device-layer connectivity follows the engine's own GDS writer
    (postprocess/gds_FinFET_SH.py): a terminal spans its device's rows; upper
    and lower source/drain terminals on the same column with the same net share
    one local interconnect (``_lisd_merged``); upper and lower gates on a column
    share poly unless their nets differ, where the writer draws a gate cut.
    CFET (archit/CFET/main.py): the top device (PC) is reached on its middle
    rows, the bottom device (BPC) on its two boundary rows. QFET: each device sits
    on the layer its tier names; same-tier sharing as on FinFET.
    Physical LVS on the GDS is out of scope here.
    """
    if family not in LVS_FAMILIES:
        return {"pass": None, "state": "not_supported", "reason": f"logical LVS covers {sorted(LVS_FAMILIES)} only"}
    names = layout.get("layer_names") or []
    if family == "QFET" and not names:
        return {"pass": None, "state": "not_supported", "reason": "QFET needs the process's layer names"}
    parent: dict[tuple, tuple] = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    segments = layout.get("segments", [])
    placement = layout.get("placement", [])
    for seg in segments:
        union(tuple(seg["a"]), tuple(seg["b"]))
    rows = sorted({n[1] for n in parent} | {t["y"] for t in placement} | {t["y"] + t["height"] for t in placement})

    terminals: dict[str, list[tuple]] = defaultdict(list)   # net -> terminal nodes
    who: dict[tuple, str] = {}
    gates_by_col: dict[tuple, list] = defaultdict(list)
    sd_by_col: dict[tuple, list] = defaultdict(list)
    for t in placement:
        x, w, y, h = t["x"], t["width"], t["y"], t["height"]
        z = _terminal_layer(t, family, names)
        if z is None:
            return {"pass": None, "state": "not_supported",
                    "reason": f"{t.get('name')}: no device layer known for this placement"}
        s_col, d_col = (x + w, x) if t["flip"] else (x, x + w)
        for role, col in (("src_net", s_col), ("gate_net", x + w / 2), ("drn_net", d_col)):
            if family == "CFET" and z == 1:
                # Top device (PC): reached only on the middle rows (engine pin_access_ri [1, 2]),
                # so a via passing the boundary rows on PC does not touch it.
                inner = [r for r in rows if y < r < y + h and (z, r, col) in parent]
                nodes = [(z, r, col) for r in (inner or [y + h / 2])]
            elif family == "CFET":
                # Bottom device (BPC, a two-row layer): reached on its boundary rows only.
                nodes = [(z, y, col), (z, y + h, col)]
            else:
                nodes = [(z, r, col) for r in rows if y <= r <= y + h]
            for n in nodes:
                find(n)
            for n in nodes[1:]:
                union(nodes[0], n)                      # a terminal spans its device's rows
            net = t[role]
            terminals[net].append(nodes[0])
            who.setdefault(nodes[0], f"{t['name']}.{role[0].upper()}")
            if role == "gate_net":
                gates_by_col[(z, col)].append((net, nodes[0]))
            else:
                sd_by_col[(z, col, net)].append(nodes[0])
    for nodes in sd_by_col.values():                    # merged local interconnect
        for n in nodes[1:]:
            union(nodes[0], n)
    for gates in gates_by_col.values():                 # shared poly unless cut
        for net, node in gates[1:]:
            if net == gates[0][0]:
                union(gates[0][1], node)

    # A wire connects everything lying on it, not only its two ends.
    lines: dict[tuple, list[tuple]] = defaultdict(list)
    for q in list(parent):
        lines[("h", q[0], q[1])].append(q)
        lines[("v", q[0], q[2])].append(q)
    for seg in segments:
        (la, ra, ca), (lb, rb, cb) = seg["a"], seg["b"]
        if la != lb:
            continue
        if ra == rb:
            lo, hi = sorted((ca, cb))
            on = [q for q in lines[("h", la, ra)] if lo <= q[2] <= hi]
        else:
            lo, hi = sorted((ra, rb))
            on = [q for q in lines[("v", la, ca)] if lo <= q[1] <= hi]
        for q in on:
            union(tuple(seg["a"]), q)

    violations: list[str] = []
    piece_net: dict[tuple, str] = {}
    signal = [n for n in terminals if n not in POWER_NETS]
    for net in sorted(signal):
        pieces: dict[tuple, list[str]] = defaultdict(list)
        for node in terminals[net]:
            pieces[find(node)].append(who.get(node, str(node)))
        if len(pieces) > 1:
            groups = "; ".join(", ".join(sorted(set(v))) for v in pieces.values())
            violations.append(f"open: net {net} is in {len(pieces)} pieces ({groups})")
        for root in pieces:
            other = piece_net.get(root)
            if other and other != net:
                violations.append(f"short: nets {sorted([net, other])} are connected")
            piece_net[root] = net
    for net in sorted(POWER_NETS & set(terminals)):
        for node in terminals[net]:
            other = piece_net.get(find(node))
            if other:
                violations.append(f"short: {who.get(node, node)} ({net}) touches net {other}")
    return {"pass": not violations, "state": "ran", "violations": violations[:50],
            "checked": {"signal_nets": len(signal), "transistors": len(placement)}}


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
