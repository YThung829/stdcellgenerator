"""The agent-facing "CP-SAT model": a declarative configuration.

The engine rebuilds its CP-SAT model from scratch on every solve (one
subprocess per solve), so there is no live model object to mutate. What an
operator manipulates is this configuration: which cell, which constraint
blocks, which built-in rules are relaxed, which placements are pinned, which
solver knobs are set. Every action is a pure function ``ModelConfig ->
ModelConfig`` (plus, for some, a solve), which is what makes episodes
replayable: fold the action events over the initial config and you have the
config at any step.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field


class Block(BaseModel):
    """A constraint block (an engine plugin) mounted on the model."""

    id: str
    source: str = ""            # plugin source; empty for a block from an artifact
    path: str = ""              # file name inside the artifact
    artifact_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ModelConfig(BaseModel):
    preset: str = "FinFET_4T_SH"
    cell: str = "INV_X1"
    netlist_id: str | None = None          # an uploaded CDL/SPICE netlist
    time_limit: int = 60
    # Upper bound on time_limit for every solve in the episode, set when the
    # episode opens (an experiment's compute budget); no action can raise it.
    time_cap: int | None = None
    seed: int = 32
    enable_routing: bool = True
    # Engine cell-config keys (metal_cost, via_cost, insert_num_db, ...).
    overrides: dict[str, Any] = Field(default_factory=dict)
    disabled_builtins: list[str] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)
    # tran name -> [x_phys, y_raw?, flip?]  (the engine's inject_placement)
    pinned: dict[str, list] = Field(default_factory=dict)
    # Names pinned automatically by route_with_placement / resolve_window. They hold
    # for that one solve; the next solve_full or solve_placement_only frees them.
    auto_pinned: list[str] = Field(default_factory=list)
    # Free-form hints that are recorded but not (yet) given to the solver.
    hints: dict[str, Any] = Field(default_factory=dict)

    def fingerprint(self) -> str:
        return hashlib.sha1(self.model_dump_json().encode()).hexdigest()[:12]

    def engine_overrides(self) -> list[str]:
        """``--override`` arguments for the engine CLI."""
        out = [f"seed={self.seed}"]
        if self.time_limit:
            out += ["max_time.value=true", f"max_time.time={self.time_limit}"]
        if not self.enable_routing:
            out.append("enable_routing=false")
        for key, value in sorted(self.overrides.items()):
            out.append(f"{key}={_literal(value)}")
        if self.pinned:
            inject = [[name, *vals] for name, vals in sorted(self.pinned.items())]
            out.append(f"inject_placement={json.dumps(inject)}")
        return out

    def artifact(self) -> dict | None:
        """The engine artifact (plugins + manifest) this config needs, if any."""
        if not self.blocks and not self.disabled_builtins:
            return None
        plugins = []
        for b in self.blocks:
            if b.source:
                plugins.append({"path": b.path or f"{b.id}.py", "source": b.source})
        manifest = {
            "plugins": [{"id": b.id, "enabled": True, "params": b.params} for b in self.blocks],
            "builtins": list(self.disabled_builtins),
        }
        return {"plugins": plugins, "manifest": manifest, "engine_patch": ""}


# Solver options that switch a built-in design rule on or off: (rule id,
# engine default, does `new` loosen the rule relative to `base`). Loosening one
# against the process's own setting relaxes that rule as surely as relax_rule
# does, so the verifier must count it the same way.
RULE_OPTIONS: dict[str, tuple] = {
    "MPO": ("pin.m1_minimum_pin_opening", 2, lambda base, new: int(new or 0) < int(base or 0)),
    "m0_pin_separation": ("pin.m0_pin_separation", False, lambda base, new: bool(base) and not new),
    "enable_via_induce": ("rule.via_induce_vertical_metal", False, lambda base, new: bool(base) and not new),
}


def parse_option_value(text: str) -> Any:
    """`true` / `2` / `null` / `external`, as the engine's --override parser reads them."""
    low = text.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "none"):
        return None
    for cast in (int, float):
        try:
            return cast(text)
        except ValueError:
            pass
    return text


def loosened_rules(overrides: dict[str, Any], process: dict[str, Any] | None = None) -> list[str]:
    """Built-in rules that `overrides` switch off relative to the process's own settings."""
    out = []
    for key, (rule_id, default, loosens) in RULE_OPTIONS.items():
        if key not in overrides:
            continue
        base = (process or {}).get(key, default)
        if loosens(base, overrides[key]):
            out.append(rule_id)
    return out


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


# Engine keys an operator may set through set_solver_option. A whitelist, not
# a pass-through: these are the knobs whose effect is understood well enough
# to learn from, and the list doubles as the action's documentation.
SOLVER_OPTIONS: dict[str, str] = {
    "metal_cost": "Per-edge cost for same-layer wire edges (int)",
    "via_cost": "Per-edge cost for adjacent-layer via edges (int)",
    "virtual_edge_cost": "Per-edge cost for non-adjacent virtual jump edges (int)",
    "insert_num_db": "Maximum number of diffusion breaks (dummy slots) allowed (int)",
    "limit_m2_usage": "Limit each net to one M2 track and each M2 track to one net (bool)",
    "enable_via_induce": "Enforce via-induced metal extension (bool)",
    "close_in_low_degree_net": "Force 2-pin nets to be diffusion shared (bool)",
    "use_placement_order_for_identical_transistors": "Order identical transistors (bool)",
    "fix_placement_across_pn": "Align placement across P/N rows (bool, FinFET)",
    "MPO": "Minimum pin opening at M1 (int)",
    "m0_pin_separation": "Enforce M0 pin separation across rows (bool)",
    "model_preset": "CP-SAT model preset id (int)",
    "num_search_workers": "CP-SAT worker threads (int)",
    "routing_stage": "internal | external (str)",
}
