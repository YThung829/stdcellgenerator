"""Reading the engine's ``.res`` result file into a structured layout.

The ``.res`` file is the one durable record of a solve (geometry is not
reproducible between solves, so it is kept rather than recomputed). It has
fixed sections:

    ** Objective value: 1021.0
    ** Placement Result **      Name X Y Flip Width Height ...
    ** Cell Information **      IO pins
    ** Routing Result **        MET ROW COL NET  =>  MET ROW COL NET
    ** Technology Parameters ** Name Value

From it we derive everything the agent, the feature layer and the UI need:
placement (for re-injection), routing segments, per-layer wirelength, via
count, and a coarse congestion grid.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

_SECTION = re.compile(r"^\*\*\s*(.+?)\s*\*\*\s*$")
_OBJECTIVE = re.compile(r"Objective value:\s*(-?[0-9.]+)")


_DEFAULT_PLACEMENT_COLS = {h: i for i, h in enumerate(
    "Name X Y Flip Width Height SrcCol SrcNet DrnCol DrnNet GCol GNet Model".split())}


def parse_res(text: str, layer_names: list[str] | None = None) -> dict:
    """Parse a .res file. ``layer_names`` maps the routing z index to the process's metal layer
    names (z=0 is the lowest, e.g. PC on FinFET); without it layers are labelled z0, z1, ..."""
    lines = text.splitlines()
    out: dict = {"objective": None, "placement": [], "pins": [], "segments": [], "tech": {}}
    if lines and (m := _OBJECTIVE.search(lines[0])):
        out["objective"] = float(m.group(1))

    section = None
    cols = _DEFAULT_PLACEMENT_COLS
    for raw in lines:
        line = raw.rstrip()
        if (m := _SECTION.match(line)):
            section = m.group(1).lower()
            continue
        if not line.strip() or set(line.strip()) <= {"-"}:
            continue
        parts = line.split()
        if section == "placement result":
            if parts[0] == "Name":
                # Columns differ by family (QFET adds a Z tier column): read them by name.
                cols = {h: i for i, h in enumerate(parts)}
                continue
            try:
                c = cols
                entry = {
                    "name": parts[c["Name"]], "x": float(parts[c["X"]]), "y": float(parts[c["Y"]]),
                    "flip": parts[c["Flip"]] != "NF", "width": float(parts[c["Width"]]),
                    "height": float(parts[c["Height"]]), "src_net": parts[c["SrcNet"]],
                    "drn_net": parts[c["DrnNet"]], "gate_net": parts[c["GNet"]],
                    "model": parts[c["Model"]] if len(parts) > c["Model"] else "",
                }
                if "Z" in c:
                    entry["tier"] = parts[c["Z"]]
                out["placement"].append(entry)
            except (IndexError, ValueError, KeyError):
                continue
        elif section == "cell information":
            if parts[0] in ("IO", "Pins"):
                continue
            out["pins"].extend(parts)
        elif section == "routing result":
            if parts[0] == "MET" or "=>" not in parts:
                continue
            try:
                i = parts.index("=>")
                a, b = parts[:i], parts[i + 1:]
                out["segments"].append({
                    "net": a[3],
                    "a": [int(a[0]), float(a[1]), float(a[2])],
                    "b": [int(b[0]), float(b[1]), float(b[2])],
                })
            except (IndexError, ValueError):
                continue
        elif section == "technology parameters":
            if parts[0] == "Name" or len(parts) < 2:
                continue
            try:
                out["tech"][parts[0]] = float(parts[1])
            except ValueError:
                out["tech"][parts[0]] = parts[1]
    out["layer_names"] = list(layer_names or [])
    out["metrics"] = layout_metrics(out)
    return out


def layer_name(layout: dict, z: int) -> str:
    names = layout.get("layer_names") or []
    return names[z] if 0 <= z < len(names) else f"z{z}"


def metal_layers(engine_src: Path, preset: str) -> list[str]:
    """Metal layer names of a preset, bottom-up, in the engine's routing z order."""
    import json
    from src.cellgen import run as engine_run  # noqa: PLC0415
    try:
        layer_file = Path(engine_run.resolve_preset(preset, repo_root=engine_src).layer_file)
        data = json.loads(layer_file.read_text(encoding="utf-8"))
    except Exception:  # unknown preset or unreadable file: fall back to z labels
        return []
    return [k for k, v in data.items() if isinstance(v, dict) and v.get("layer_type") == "metal"]


def layout_metrics(layout: dict) -> dict:
    """Numbers that describe how hard the routing was, independent of objective."""
    wire = Counter()
    vias = 0
    nets = set()
    for seg in layout["segments"]:
        (la, ra, ca), (lb, rb, cb) = seg["a"], seg["b"]
        nets.add(seg["net"])
        if la != lb:
            vias += abs(la - lb)
        else:
            wire[layer_name(layout, la)] += abs(ra - rb) + abs(ca - cb)
    top = max((max(s["a"][0], s["b"][0]) for s in layout["segments"]), default=0)
    xs = [p["x"] + p["width"] for p in layout["placement"]] or [0]
    width = max(xs)
    return {
        "via_count": vias,
        "wirelength": round(sum(wire.values()), 2),
        "wirelength_by_layer": dict(wire),
        "net_count": len(nets),
        "segment_count": len(layout["segments"]),
        "transistors": len(layout["placement"]),
        "flipped": sum(1 for p in layout["placement"] if p["flip"]),
        "cell_width": width,
        "top_layer_used": top,
        "top_layer": layer_name(layout, top) if layout["segments"] else None,
        "congestion": congestion(layout),
    }


def congestion(layout: dict, bins: int = 8) -> dict:
    """Segment endpoints per column bin and layer: a coarse congestion map.

    Not a router's congestion estimate -- the engine routes exactly -- but it
    shows where the wiring piles up, which is what the hotspot features and
    the agent's text summary need.
    """
    cols = [c for s in layout["segments"] for c in (s["a"][2], s["b"][2])]
    if not cols:
        return {"bins": bins, "grid": {}, "max": 0, "hot_bin": None}
    lo, hi = min(cols), max(cols)
    span = (hi - lo) or 1.0
    grid: dict[str, list[int]] = defaultdict(lambda: [0] * bins)
    for s in layout["segments"]:
        for (layer, _r, c) in (s["a"], s["b"]):
            idx = min(bins - 1, int((c - lo) / span * bins))
            grid[layer_name(layout, layer)][idx] += 1
    totals = [sum(g[i] for g in grid.values()) for i in range(bins)]
    hot = max(range(bins), key=lambda i: totals[i])
    return {"bins": bins, "grid": dict(grid), "totals": totals, "max": max(totals),
            "hot_bin": hot, "col_range": [lo, hi]}


def parse_var_placement(var_text: str) -> dict[str, dict]:
    """Per-transistor ``y`` (row index) and ``flip`` from the ``.var`` dump.

    ``inject_placement`` takes the physical X from ``.res`` but the raw Y
    variable value, which only ``.var`` has.
    """
    out: dict[str, dict] = defaultdict(dict)
    for line in var_text.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        value, name = parts
        for suffix in ("_x", "_y", "_flip"):
            if name.endswith(suffix):
                base = name[: -len(suffix)]
                if base and not base.startswith(("tran_", "has_")) and "_at_" not in base:
                    try:
                        out[base][suffix[1:]] = int(value)
                    except ValueError:
                        pass
    return {k: v for k, v in out.items() if "y" in v}


def placement_injection(res_path: Path, var_path: Path | None = None,
                        names: list[str] | None = None) -> list[list]:
    """``inject_placement`` entries that pin a solved placement in place."""
    layout = parse_res(res_path.read_text(encoding="utf-8", errors="replace"))
    var = {}
    if var_path is not None and var_path.is_file():
        var = parse_var_placement(var_path.read_text(encoding="utf-8", errors="replace"))
    out = []
    for p in layout["placement"]:
        if names is not None and p["name"] not in names:
            continue
        entry: list = [p["name"], p["x"]]
        if p["name"] in var:
            entry += [var[p["name"]]["y"], bool(p["flip"])]
        out.append(entry)
    return out
