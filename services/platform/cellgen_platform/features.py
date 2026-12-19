"""State featurization: what the agent reads and what the models learn from.

Two views of the same state:

* ``summary``  -- a short text for the LLM ("6 transistors, 5 nets, M2 carries
                  70% of the wire, hot spot in columns 120-165 ...").
* ``vector``   -- a fixed-length numeric vector for the effect predictor and
                  case retrieval. Its layout is versioned (``VERSION``) so a
                  stored vector is never compared against a different layout.

Netlist statistics come from the CDL itself, so a state has features before
it has ever been solved.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

VERSION = 1

VECTOR_FIELDS = [
    "transistors", "nets", "fanout_max", "pins",
    "solved", "objective", "walltime", "via_count", "wirelength",
    "wl_m0", "wl_m1", "wl_m2", "flipped", "cell_width", "top_layer_used",
    "congestion_max", "congestion_hot_frac",
    "pinned", "disabled_builtins", "blocks", "time_limit",
    "metal_cost", "via_cost", "insert_num_db", "routing_enabled",
]


@lru_cache(maxsize=256)
def netlist_stats(cdl_path: str, cell: str) -> dict:
    path = Path(cdl_path)
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"^\.SUBCKT\s+{re.escape(cell)}\s+(.*?)$(.*?)^\.ENDS", text,
                  re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if not m:
        return {}
    pins = m.group(1).split()
    devices = [ln.split() for ln in m.group(2).splitlines() if ln.strip() and ln.strip()[0] in "Mm"]
    net_deg: dict[str, int] = {}
    for d in devices:
        for net in d[1:4]:
            net_deg[net] = net_deg.get(net, 0) + 1
    signal = {n: k for n, k in net_deg.items() if n.upper() not in ("VDD", "VSS")}
    return {
        "transistors": len(devices),
        "nets": len(signal),
        "fanout_max": max(signal.values(), default=0),
        "pins": len([p for p in pins if p.upper() not in ("VDD", "VSS")]),
        "nmos": sum(1 for d in devices if "nmos" in " ".join(d).lower()),
        "pmos": sum(1 for d in devices if "pmos" in " ".join(d).lower()),
    }


def featurize(config: dict, result: dict | None, netlist: dict) -> tuple[list[float], dict]:
    """Return ``(vector, named)`` for a model config and its latest result."""
    named: dict[str, float] = {k: 0.0 for k in VECTOR_FIELDS}
    for k in ("transistors", "nets", "fanout_max", "pins"):
        named[k] = float(netlist.get(k, 0))
    ov = config.get("overrides", {})
    named["pinned"] = float(len(config.get("pinned", {})))
    named["disabled_builtins"] = float(len(config.get("disabled_builtins", [])))
    named["blocks"] = float(len(config.get("blocks", [])))
    named["time_limit"] = float(config.get("time_limit", 0))
    named["metal_cost"] = float(ov.get("metal_cost", 1))
    named["via_cost"] = float(ov.get("via_cost", 3))
    named["insert_num_db"] = float(ov.get("insert_num_db", -1))
    named["routing_enabled"] = 1.0 if config.get("enable_routing", True) else 0.0

    if result:
        solved = result.get("status") in ("OPTIMAL", "FEASIBLE")
        named["solved"] = 1.0 if solved else 0.0
        named["objective"] = float(result.get("objective") or 0.0)
        named["walltime"] = float(result.get("walltime") or 0.0)
        m = (result.get("layout_metrics") or {})
        named["via_count"] = float(m.get("via_count", 0))
        named["wirelength"] = float(m.get("wirelength", 0))
        by_layer = m.get("wirelength_by_layer", {})
        for layer in ("M0", "M1", "M2"):
            named[f"wl_{layer.lower()}"] = float(by_layer.get(layer, 0))
        named["flipped"] = float(m.get("flipped", 0))
        named["cell_width"] = float(m.get("cell_width", 0))
        named["top_layer_used"] = float(m.get("top_layer_used", 0))
        cg = m.get("congestion") or {}
        named["congestion_max"] = float(cg.get("max", 0))
        totals = cg.get("totals") or []
        named["congestion_hot_frac"] = (max(totals) / sum(totals)) if totals and sum(totals) else 0.0
    return [named[k] for k in VECTOR_FIELDS], named


def summarize(config: dict, result: dict | None, netlist: dict) -> str:
    lines = [f"Cell {config.get('cell')} on {config.get('preset')}"
             + (f" (uploaded netlist {config['netlist_id']})" if config.get("netlist_id") else "")]
    if netlist:
        lines.append(f"Netlist: {netlist.get('transistors', '?')} transistors "
                     f"({netlist.get('nmos', '?')}N/{netlist.get('pmos', '?')}P), "
                     f"{netlist.get('nets', '?')} signal nets, {netlist.get('pins', '?')} IO pins, "
                     f"max fanout {netlist.get('fanout_max', '?')}")
    knobs = []
    if config.get("overrides"):
        knobs.append("overrides " + ", ".join(f"{k}={v}" for k, v in config["overrides"].items()))
    if config.get("pinned"):
        knobs.append(f"{len(config['pinned'])} transistors pinned")
    if config.get("disabled_builtins"):
        knobs.append("relaxed rules " + ", ".join(config["disabled_builtins"]))
    if config.get("blocks"):
        knobs.append("blocks " + ", ".join(b["id"] for b in config["blocks"]))
    if not config.get("enable_routing", True):
        knobs.append("placement-only")
    lines.append("Model: " + ("; ".join(knobs) if knobs else "engine defaults")
                 + f"; time limit {config.get('time_limit')}s, seed {config.get('seed')}")
    if not result:
        lines.append("Not solved yet.")
        return "\n".join(lines)
    lines.append(f"Last solve: {result.get('status')}, objective {result.get('objective')}, "
                 f"{result.get('walltime')}s")
    m = result.get("layout_metrics") or {}
    if m:
        wl = m.get("wirelength") or 0
        by = m.get("wirelength_by_layer", {})
        share = ", ".join(f"{k} {v / wl:.0%}" for k, v in sorted(by.items()) if wl)
        lines.append(f"Routing: {m.get('via_count')} vias, wirelength {wl} ({share}), "
                     f"top layer {m.get('top_layer') or m.get('top_layer_used')}, {m.get('flipped')} flipped, "
                     f"cell width {m.get('cell_width')}")
        cg = m.get("congestion") or {}
        if cg.get("totals"):
            lo, hi = cg.get("col_range", [0, 0])
            span = (hi - lo) / cg["bins"] if cg.get("bins") else 0
            b = cg["hot_bin"]
            lines.append(f"Hot spot: columns {lo + b * span:.0f}-{lo + (b + 1) * span:.0f} "
                         f"({cg['totals'][b]} of {sum(cg['totals'])} segment ends)")
    v = result.get("verifier") or {}
    if v:
        st = v.get("checks", {}).get("structure", {})
        lines.append("Verifier: " + ("PASS" if v.get("pass") else "FAIL")
                     + (f" -- {'; '.join(st.get('violations', [])[:3])}" if st.get("violations") else ""))
    return "\n".join(lines)
