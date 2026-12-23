"""Action definitions: the only verbs anyone -- human, cloud model, local
agent, auto-explorer -- can use on the platform.

Each action has a fixed name, a version, typed parameters (Pydantic, whose
JSON Schema is handed to LLMs verbatim as the tool schema), and either:

* a pure transformation of the ModelConfig (``apply``), optionally followed
  by a solve (``solves=True``), or
* a read-only query (``readonly=True``), answered by the service.

Bump ``version`` whenever an action's meaning changes; events record the
version they were executed with, so old trajectories stay interpretable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from cellgen_platform.layout import placement_injection
from cellgen_platform.modelconfig import SOLVER_OPTIONS, Block, ModelConfig


class ActionError(ValueError):
    """The action cannot be applied in the current state (a precondition failed)."""


@dataclass
class Context:
    """What an action may look at besides the config: the latest solution."""

    last_res: Path | None = None
    last_var: Path | None = None
    last_layout: dict | None = None
    resolve_block: Callable[[str], Block] | None = None
    resolve_netlist: Callable[[str], bool] | None = None
    # (spec, replaces) -> analysis with the id to mount; saves the block
    compose_block: Callable[[dict, str | None], dict] | None = None


@dataclass
class ActionDef:
    name: str
    version: int
    description: str
    params: type[BaseModel]
    apply: Callable[[ModelConfig, Any, Context], ModelConfig] | None = None
    solves: bool = False
    readonly: bool = False
    category: str = "model"

    def tool_schema(self) -> dict:
        schema = self.params.model_json_schema()
        schema.pop("title", None)
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": schema}}

    def describe(self) -> dict:
        return {"name": self.name, "version": self.version, "description": self.description,
                "readonly": self.readonly, "solves": self.solves, "category": self.category,
                "schema": self.params.model_json_schema()}


REGISTRY: dict[str, ActionDef] = {}


def action(name: str, version: int, description: str, params: type[BaseModel], *,
           solves: bool = False, readonly: bool = False, category: str = "model"):
    def deco(fn):
        REGISTRY[name] = ActionDef(name, version, description, params, fn, solves, readonly, category)
        return fn
    return deco


def readonly_action(name: str, version: int, description: str, params: type[BaseModel],
                    category: str = "query"):
    REGISTRY[name] = ActionDef(name, version, description, params, None, False, True, category)


# --------------------------------------------------------------------- params

class NoParams(BaseModel):
    pass


class LoadCell(BaseModel):
    cell: str = Field(description="Subckt name, e.g. NAND2_X1")
    preset: str | None = Field(None, description="Must be the episode's own preset (or omitted): the process is "
                               "the resource budget and cannot change within an episode")
    netlist_id: str | None = Field(None, description="An uploaded netlist id; omit for the preset's library")


class Solve(BaseModel):
    time_limit: int | None = Field(None, ge=1, le=3600, description="Seconds; default keeps the current limit")
    seed: int | None = Field(None, description="Solver seed; default keeps the current seed")


class RouteWithPlacement(BaseModel):
    time_limit: int | None = Field(None, ge=1, le=3600)
    keep_flip: bool = Field(True, description="Also pin each transistor's flip (mirror) state")


class ResolveWindow(BaseModel):
    x_min: float = Field(description="Window left edge (physical x, same units as the placement table)")
    x_max: float = Field(description="Window right edge")
    time_limit: int | None = Field(None, ge=1, le=3600)


class Pin(BaseModel):
    name: str = Field(description="Transistor instance, e.g. MM0S0")
    x: float = Field(description="Physical x (from the placement table)")
    y: int | None = Field(None, description="Row variable value; omit to leave free")
    flip: bool | None = Field(None, description="Mirror; omit to leave free")


class SetHint(BaseModel):
    pins: list[Pin] = Field(description="Placements to pin")


class FixInstances(BaseModel):
    names: list[str] = Field(description="Transistors to fix at their current solved position")


class UnfixInstances(BaseModel):
    names: list[str] = Field(default_factory=list, description="Transistors to release; empty = all")


class EnableMirror(BaseModel):
    names: list[str] = Field(description="Transistors whose mirror state to set")
    flip: bool | None = Field(None, description="true/false to force; null to let the solver choose")


class DummySlots(BaseModel):
    count: int = Field(ge=0, le=8, description="Max diffusion breaks (dummy slots) the solver may insert")


class ObjectiveWeights(BaseModel):
    metal_cost: int | None = Field(None, ge=0, le=100, description="Same-layer wire edge cost (architecture default 1)")
    via_cost: int | None = Field(None, ge=0, le=100,
                                 description="Via edge cost (architecture default: FinFET 5, CFET 5, QFET 3)")
    virtual_edge_cost: int | None = Field(None, ge=0, le=100, description=(
        "Long jump cost: QFET non-adjacent virtual edges (default 5), CFET BPC-M0 long vias (default 4 x via)"))
    reset_others: bool = Field(False, description="Weights not given here return to the architecture default")


class SolverOption(BaseModel):
    key: Literal[tuple(SOLVER_OPTIONS)] = Field(  # type: ignore[valid-type]
        description="; ".join(f"{k}: {v}" for k, v in SOLVER_OPTIONS.items()))
    value: Any = Field(description="New value (int / bool / str per key)")


class RuleRef(BaseModel):
    rule_id: str = Field(description="Built-in constraint id, e.g. placement.diffusion_alignment")


class AddBlock(BaseModel):
    block_id: str = Field(description="Constraint block (plugin) id from the block library")
    params: dict[str, Any] = Field(default_factory=dict, description="Parameter overrides for the block")


class RemoveBlock(BaseModel):
    block_id: str


class ComposeBlock(BaseModel):
    spec: dict[str, Any] = Field(description=(
        "A constraint in the algebra (schema smtcell/constraint-algebra@1): "
        "{schema, id, stage, tech, statements:[{per?, assert, soft?}]}. Composed from existing "
        "primitives only; it is validated before anything is solved."))
    replaces: str | None = Field(None, description="Built-in rule id this block stands in for; that rule is relaxed")
    params: dict[str, Any] = Field(default_factory=dict, description="Parameter values for the block")


class QueryKnowledge(BaseModel):
    query: str = Field(description="What you want to know, in words")
    limit: int = Field(6, ge=1, le=20)


class Finish(BaseModel):
    outcome: Literal["success", "abandoned"] = Field(description="Did the episode reach its goal?")
    summary: str = Field("", description="What was achieved, and what the real goal turned out to be")


# -------------------------------------------------------------------- actions

@action("load_cell", 1, "Select the cell (or an uploaded netlist) to work on, within the episode's process. Clears pinned placements.",
        LoadCell, category="setup")
def _load_cell(cfg: ModelConfig, p: LoadCell, ctx: Context) -> ModelConfig:
    if p.netlist_id and ctx.resolve_netlist and not ctx.resolve_netlist(p.netlist_id):
        raise ActionError(f"unknown netlist {p.netlist_id}")
    if p.preset and p.preset != cfg.preset:
        # The process -- its M0/M1 tracks, gear ratio, pitch -- is the episode's
        # resource budget. Switching to a roomier one would solve a different,
        # easier problem; open a new episode for another process instead.
        raise ActionError(f"the process is fixed for this episode ({cfg.preset}); "
                          f"open a new episode to work on {p.preset}")
    return cfg.model_copy(update={
        "cell": p.cell, "preset": p.preset or cfg.preset, "netlist_id": p.netlist_id,
        "pinned": {}, "auto_pinned": []})


def _release_auto(cfg: ModelConfig) -> dict:
    """Drop the pins route_with_placement / resolve_window added for their own solve."""
    auto = set(cfg.auto_pinned)
    return {"pinned": {k: v for k, v in cfg.pinned.items() if k not in auto}, "auto_pinned": []}


@action("solve_full", 1, "Solve placement and routing together for the current model. Always time-limited. "
        "Transistors you pinned (set_hint, fix_instances, enable_mirror) stay pinned; the temporary pins "
        "of route_with_placement and resolve_window are released first.",
        Solve, solves=True, category="solve")
def _solve_full(cfg: ModelConfig, p: Solve, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={**_release_auto(cfg),
        "enable_routing": True,
        "time_limit": p.time_limit or cfg.time_limit, "seed": cfg.seed if p.seed is None else p.seed})


@action("solve_placement_only", 1, "Solve placement only (routing disabled). Use before route_with_placement to explore routing on a fixed placement.",
        Solve, solves=True, category="solve")
def _solve_placement(cfg: ModelConfig, p: Solve, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={**_release_auto(cfg),
        "enable_routing": False,
        "time_limit": p.time_limit or cfg.time_limit, "seed": cfg.seed if p.seed is None else p.seed})


@action("route_with_placement", 1, "Pin every transistor at its position in the latest solution and solve routing again with the current knobs. The pins hold for this solve only: the next solve_full frees them (use fix_instances to keep some).",
        RouteWithPlacement, solves=True, category="solve")
def _route_with_placement(cfg: ModelConfig, p: RouteWithPlacement, ctx: Context) -> ModelConfig:
    if ctx.last_res is None:
        raise ActionError("no solved placement yet: run solve_full or solve_placement_only first")
    pinned = {}
    for entry in placement_injection(ctx.last_res, ctx.last_var):
        name, *vals = entry
        if not p.keep_flip and len(vals) > 2:
            vals = vals[:2]
        pinned[name] = vals
    mine = {k: v for k, v in cfg.pinned.items() if k not in set(cfg.auto_pinned)}
    return cfg.model_copy(update={"pinned": {**pinned, **mine},
                                  "auto_pinned": sorted(set(pinned) - set(mine)), "enable_routing": True,
                                  "time_limit": p.time_limit or cfg.time_limit})


@action("resolve_window", 1, "Large-neighbourhood move: pin every transistor outside [x_min, x_max] where it is, free those inside, and re-solve.",
        ResolveWindow, solves=True, category="solve")
def _resolve_window(cfg: ModelConfig, p: ResolveWindow, ctx: Context) -> ModelConfig:
    if ctx.last_res is None or ctx.last_layout is None:
        raise ActionError("no solution to repair yet: run solve_full first")
    if p.x_max <= p.x_min:
        raise ActionError("x_max must be greater than x_min")
    inside = {t["name"] for t in ctx.last_layout["placement"] if p.x_min <= t["x"] <= p.x_max}
    if not inside:
        raise ActionError("the window contains no transistor")
    outside = [t["name"] for t in ctx.last_layout["placement"] if t["name"] not in inside]
    pinned = {e[0]: e[1:] for e in placement_injection(ctx.last_res, ctx.last_var, names=outside)}
    mine = {k: v for k, v in cfg.pinned.items() if k not in set(cfg.auto_pinned) and k not in inside}
    return cfg.model_copy(update={"pinned": {**pinned, **mine},
                                  "auto_pinned": sorted(set(pinned) - set(mine)), "enable_routing": True,
                                  "time_limit": p.time_limit or cfg.time_limit})


@action("set_hint", 1, "Pin specific transistors to given positions (x, optional row and mirror).", SetHint)
def _set_hint(cfg: ModelConfig, p: SetHint, ctx: Context) -> ModelConfig:
    pinned = dict(cfg.pinned)
    for pin in p.pins:
        vals: list = [pin.x]
        if pin.y is not None:
            vals.append(pin.y)
            if pin.flip is not None:
                vals.append(pin.flip)
        pinned[pin.name] = vals
    return cfg.model_copy(update={"pinned": pinned,
                                  "auto_pinned": [n for n in cfg.auto_pinned if n not in pinned]})


@action("fix_instances", 1, "Fix transistors at their position in the latest solution.", FixInstances)
def _fix(cfg: ModelConfig, p: FixInstances, ctx: Context) -> ModelConfig:
    if ctx.last_res is None:
        raise ActionError("no solution yet to fix instances from")
    found = {e[0]: e[1:] for e in placement_injection(ctx.last_res, ctx.last_var, names=p.names)}
    missing = sorted(set(p.names) - set(found))
    if missing:
        raise ActionError(f"not in the latest placement: {missing}")
    return cfg.model_copy(update={"pinned": {**cfg.pinned, **found},
                                  "auto_pinned": [n for n in cfg.auto_pinned if n not in found]})


@action("unfix_instances", 1, "Release pinned transistors (all of them when names is empty).", UnfixInstances)
def _unfix(cfg: ModelConfig, p: UnfixInstances, ctx: Context) -> ModelConfig:
    if not p.names:
        return cfg.model_copy(update={"pinned": {}, "auto_pinned": []})
    unknown = sorted(set(p.names) - set(cfg.pinned))
    if unknown:
        raise ActionError(f"not pinned: {unknown}; pinned now: {sorted(cfg.pinned)} (names=[] releases all)")
    return cfg.model_copy(update={"pinned": {k: v for k, v in cfg.pinned.items() if k not in p.names},
                                  "auto_pinned": [n for n in cfg.auto_pinned if n not in p.names]})


@action("enable_mirror", 1, "Set or free the mirror (flip) state of transistors. Pins x from the latest solution when not already pinned.", EnableMirror)
def _mirror(cfg: ModelConfig, p: EnableMirror, ctx: Context) -> ModelConfig:
    pinned = dict(cfg.pinned)
    current = {}
    if ctx.last_res is not None:
        current = {e[0]: e[1:] for e in placement_injection(ctx.last_res, ctx.last_var, names=p.names)}
    for name in p.names:
        vals = list(pinned.get(name) or current.get(name) or [])
        if len(vals) < 2:
            raise ActionError(f"{name}: no position known yet -- enable_mirror pins a transistor where the "
                              "latest feasible solution put it, so it needs one. Before the first feasible "
                              "solve, use set_hint (with a position) or enable_dummy_slots instead.")
        vals = vals[:2]
        if p.flip is not None:
            vals.append(p.flip)
        pinned[name] = vals
    return cfg.model_copy(update={"pinned": pinned,
                                  "auto_pinned": [n for n in cfg.auto_pinned if n not in p.names]})


@action("enable_dummy_slots", 1, "Allow up to `count` diffusion breaks (dummy slots), which can open routing channels at the cost of width.", DummySlots)
def _dummy(cfg: ModelConfig, p: DummySlots, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={"overrides": {**cfg.overrides, "insert_num_db": p.count}})


@action("set_objective_weights", 1, "Change the routing cost weights (wire vs via vs virtual edges).", ObjectiveWeights)
def _weights(cfg: ModelConfig, p: ObjectiveWeights, ctx: Context) -> ModelConfig:
    ov = dict(cfg.overrides)
    for k, v in p.model_dump(exclude={"reset_others"}).items():
        if v is not None:
            ov[k] = v
        elif p.reset_others:
            ov.pop(k, None)
    return cfg.model_copy(update={"overrides": ov})


@action("set_solver_option", 1, "Set one whitelisted engine option (speed-ups, routing switches, CP-SAT preset).", SolverOption)
def _option(cfg: ModelConfig, p: SolverOption, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={"overrides": {**cfg.overrides, p.key: p.value}})


@action("relax_rule", 1, "Switch off one built-in constraint (a rule) for this model. Use with care: the verifier still judges the result.", RuleRef, category="rules")
def _relax(cfg: ModelConfig, p: RuleRef, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={"disabled_builtins": sorted(set(cfg.disabled_builtins) | {p.rule_id})})


@action("restore_rule", 1, "Switch a relaxed built-in constraint back on.", RuleRef, category="rules")
def _restore(cfg: ModelConfig, p: RuleRef, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={"disabled_builtins": [r for r in cfg.disabled_builtins if r != p.rule_id]})


@action("add_block", 1, "Mount a constraint block (plugin) from the block library on the model.", AddBlock, category="rules")
def _add_block(cfg: ModelConfig, p: AddBlock, ctx: Context) -> ModelConfig:
    if ctx.resolve_block is None:
        raise ActionError("no block library available")
    block = ctx.resolve_block(p.block_id).model_copy(update={"params": p.params})
    blocks = [b for b in cfg.blocks if b.id != p.block_id] + [block]
    return cfg.model_copy(update={"blocks": blocks})


@action("compose_block", 1,
        "Compose a new constraint block from algebra primitives, save it to the library and mount it. "
        "If the library already has the same constraint (by meaning), that one is mounted instead.",
        ComposeBlock, category="rules")
def _compose_block(cfg: ModelConfig, p: ComposeBlock, ctx: Context) -> ModelConfig:
    if ctx.compose_block is None or ctx.resolve_block is None:
        raise ActionError("no algebra library available")
    made = ctx.compose_block(p.spec, p.replaces)
    block = ctx.resolve_block(made["id"]).model_copy(update={"params": p.params})
    blocks = [b for b in cfg.blocks if b.id != block.id] + [block]
    disabled = sorted(set(cfg.disabled_builtins) | ({p.replaces} if p.replaces else set()))
    return cfg.model_copy(update={"blocks": blocks, "disabled_builtins": disabled})


@action("remove_block", 1, "Unmount a constraint block.", RemoveBlock, category="rules")
def _remove_block(cfg: ModelConfig, p: RemoveBlock, ctx: Context) -> ModelConfig:
    return cfg.model_copy(update={"blocks": [b for b in cfg.blocks if b.id != p.block_id]})


@action("finish", 1, "End the episode, stating whether the goal was reached and what the real goal was.", Finish, category="episode")
def _finish(cfg: ModelConfig, p: Finish, ctx: Context) -> ModelConfig:
    return cfg


readonly_action("query_state", 1, "Read the current model, latest solve, layout metrics and a text summary.", NoParams)
readonly_action("query_knowledge", 1, "Search the explicit brain: rules, playbook strategies, wiki pages and similar past cases.", QueryKnowledge)
readonly_action("run_verifier", 1, "Run the independent verifier on the latest solution.", NoParams)
readonly_action("predict_effects", 1, "Ask the effect predictor (implicit brain) to rank candidate actions for the current state.", NoParams)


def get(name: str) -> ActionDef:
    if name not in REGISTRY:
        raise ActionError(f"unknown action {name!r}; known: {sorted(REGISTRY)}")
    return REGISTRY[name]


def tool_schemas(exclude: set[str] | None = None) -> list[dict]:
    exclude = exclude or set()
    return [a.tool_schema() for n, a in REGISTRY.items() if n not in exclude]


# Candidate actions the predictor ranks (with representative parameters).
CANDIDATES: list[tuple[str, dict]] = [
    ("solve_full", {}),
    ("route_with_placement", {}),
    ("enable_dummy_slots", {"count": 1}),
    ("enable_dummy_slots", {"count": 2}),
    ("set_objective_weights", {"via_cost": 8}),
    ("set_objective_weights", {"via_cost": 2}),
    ("set_objective_weights", {"metal_cost": 2}),
    ("set_solver_option", {"key": "limit_m2_usage", "value": False}),
    ("set_solver_option", {"key": "close_in_low_degree_net", "value": True}),
    ("unfix_instances", {"names": []}),
]
