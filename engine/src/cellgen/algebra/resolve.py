"""Turn a selector into the thing it names, against a live solve instance.

Index selectors become iteration domains; var selectors become lists of
CP-SAT BoolVars. Everything here reads the engine through the same surfaces
the hand-written constraints use -- ``inst.lgg``, ``inst.q_tech`` and the
variable containers -- so an algebra constraint sees exactly what a Python
one does.

VOCABULARY, AND WHY IT IS NOT THE ENGINE'S
------------------------------------------
The algebra says ``parity="gate"``; the LGG says ``parity="even"``. The
translation lives here, on purpose. ``is_even_col``'s own docstring reads
"i.e. a gate col", so the engine already thinks in gate/source-drain terms
and merely spells it positionally. A process engineer filling in a spec
should write what they mean, not an index convention -- and keeping the
mapping in one function means a future layer with a different column order
breaks here, loudly, instead of silently selecting the wrong half of a cell.

Likewise ``tiers`` yields placement LAYER NAMES, not z indices, because a
name is what a person can check against the process. The index is looked up
where one is needed.
"""
from __future__ import annotations

from typing import Any, Iterable

from .terms import AlgebraError, Ref, Selector

# The algebra's words for a column's role -> the LGG's positional parity.
_PARITY = {"gate": "even", "sd": "odd", "any": None}


class Env(dict):
    """Names bound by enclosing ``per`` loops, plus the plugin's parameters."""

    def deref(self, value: Any, where: str) -> Any:
        if isinstance(value, Ref):
            if value.name not in self:
                raise AlgebraError(f"{where}: ${value.name} is not bound")
            return self[value.name]
        if isinstance(value, list):
            return [self.deref(v, where) for v in value]
        return value


def _args(sel: Selector, env: Env, where: str) -> dict:
    return {k: env.deref(v, where) for k, v in sel.args.items()}


def _parity(a: dict, where: str):
    p = a.get("parity", "any")
    if p not in _PARITY:
        raise AlgebraError(f"{where}: parity must be one of {sorted(_PARITY)}, got {p!r}")
    return _PARITY[p]


def tier_names(inst) -> list[str]:
    """Placement layers, in a stable order. One per device tier."""
    return sorted(inst.q_tech.placement_layer_names)


def resolve_index(sel: Selector, inst, env: Env, where: str) -> list:
    """An iteration domain: the values a ``per`` binding walks."""
    a = _args(sel, env, where)

    if sel.kind == "tiers":
        return tier_names(inst)

    if sel.kind == "cols":
        layer = a.get("layer") or tier_names(inst)[0]
        return list(inst.lgg.cols_in_layer(layer, _parity(a, where)))

    if sel.kind == "rows":
        layer = a.get("layer") or tier_names(inst)[0]
        return list(inst.lgg.rows_in_layer(layer, _parity(a, where)))

    if sel.kind == "layers":
        names = list(inst.lgg.layer_to_idx)
        if "kind" in a:
            names = [n for n in names if inst.lgg.layer_kind(n) == a["kind"]]
        if "dir" in a:
            names = [n for n in names
                     if inst.lgg.layer_to_direction.get(n) == a["dir"]]
        return names

    raise AlgebraError(f"{where}: {sel.kind!r} is not an index selector")


def _edge_layers(u, v) -> tuple[int, int]:
    return u[0], v[0]


def _iter_edges(inst) -> Iterable[tuple]:
    return inst.lgg.edges()


def resolve_vars(sel: Selector, inst, env: Env, where: str) -> list:
    """A list of BoolVars -- what ``count`` counts."""
    a = _args(sel, env, where)

    if sel.kind == "named":
        container = a.get("container")
        if not container:
            raise AlgebraError(f"{where}: named() needs 'container'")
        try:
            obj = getattr(inst, container)
        except AttributeError as exc:
            raise AlgebraError(
                f"{where}: the instance has no container {container!r}") from exc
        for step in a.get("key", []):
            try:
                obj = obj[step]
            except (KeyError, IndexError, TypeError) as exc:
                raise AlgebraError(
                    f"{where}: {container}{a['key']!r} -- no entry {step!r}") from exc
        return [obj] if not isinstance(obj, (list, tuple)) else list(obj)

    if sel.kind == "vias":
        # A via is a cross-layer edge whose endpoints share (row, col). When a
        # tier is named, keep only vias adjacent to it -- the same rule
        # routing._gather_contact_via_vars applies.
        zi = None
        if "tier" in a:
            name = a["tier"]
            zi = inst.lgg.layer_to_idx[name] if isinstance(name, str) else int(name)
        col = a.get("col")
        rows = a.get("rows")
        if rows is None and "row" in a:
            rows = [a["row"]]
        rows = set(rows) if rows is not None else None

        out = []
        for u, v in _iter_edges(inst):
            if u[0] == v[0]:
                continue                      # same layer: wire, not via
            if u[1] != v[1] or u[2] != v[2]:
                continue                      # not a straight vertical via
            if col is not None and u[2] != col:
                continue
            if rows is not None and u[1] not in rows:
                continue
            if zi is not None:
                pair = {u[0], v[0]}
                if zi not in pair or (pair - {zi}).pop() not in (zi - 1, zi + 1):
                    continue
            out.append(inst.edge_vars[(u, v)])
        return out

    if sel.kind == "edges":
        layer = a.get("layer")
        zi = (inst.lgg.layer_to_idx[layer] if isinstance(layer, str)
              else layer if layer is None else int(layer))
        row, col = a.get("row"), a.get("col")
        match = a.get("match", "along")
        want_cross = a.get("cross_layer")
        direction = a.get("dir")

        out = []
        for u, v in _iter_edges(inst):
            cross = u[0] != v[0]
            if want_cross is not None and cross != bool(want_cross):
                continue
            if zi is not None and zi not in _edge_layers(u, v):
                continue
            if match == "touch":
                if row is not None and row not in (u[1], v[1]):
                    continue
                if col is not None and col not in (u[2], v[2]):
                    continue
            else:
                if row is not None and not (u[1] == row and v[1] == row):
                    continue
                if col is not None and not (u[2] == col and v[2] == col):
                    continue
            if direction is not None and not cross:
                # H runs along a row (col changes); V runs along a col.
                is_h = u[1] == v[1] and u[2] != v[2]
                if (direction == "H") != is_h:
                    continue
            out.append(inst.edge_vars[(u, v)])
        return out

    raise AlgebraError(f"{where}: {sel.kind!r} is not a var selector")
