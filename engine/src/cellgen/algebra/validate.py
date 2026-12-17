"""Static checks on a spec, with no solver and no instance.

This is the half of the payoff that an opaque Python plugin cannot give you.
A `@constraint` function is only known to be wrong when it runs -- and on a
model this size, "when it runs" can be minutes in. Every error below is
caught in milliseconds, before anything is built:

  * a selector kind that does not exist, or an argument name that does not
    (a typo'd filter would otherwise silently select everything);
  * an index set where a var set belongs -- ``count(cols(...))`` cannot mean
    anything, since columns are not variables;
  * a ``$ref`` with nothing to bind it: not a ``per`` variable in scope, not
    a declared parameter;
  * a ``per`` that shadows a name already bound;
  * an enum value (parity, direction, layer kind, comparison op) outside its
    set.

Errors are returned as a list rather than raised one at a time, so a spec
with four mistakes reports four, not the first.
"""
from __future__ import annotations

from .terms import (
    INDEX_SELECTORS,
    MATCHES,
    OPS,
    PARITIES,
    DIRECTIONS,
    LAYER_KINDS,
    VAR_SELECTORS,
    Ref,
    Relation,
    Selector,
    Spec,
    Statement,
)

_ENUMS = {"parity": PARITIES, "dir": DIRECTIONS, "kind": LAYER_KINDS,
          "match": MATCHES}


def _refs_in(value) -> list[Ref]:
    if isinstance(value, Ref):
        return [value]
    if isinstance(value, list):
        return [r for v in value for r in _refs_in(v)]
    return []


def _check_selector(sel: Selector, where: str, bound: set[str], out: list[str]) -> None:
    table = INDEX_SELECTORS if sel.is_index else VAR_SELECTORS if sel.is_var else None
    if table is None:
        known = sorted(set(INDEX_SELECTORS) | set(VAR_SELECTORS))
        out.append(f"{where}: unknown selector {sel.kind!r}; known: {known}")
        return
    allowed = table[sel.kind]
    for arg in sorted(sel.args):
        if arg not in allowed:
            out.append(f"{where}: selector {sel.kind!r} has no argument {arg!r}; "
                       f"allowed: {sorted(allowed) or '(none)'}")
            continue
        val = sel.args[arg]
        if arg in _ENUMS and not isinstance(val, Ref) and val not in _ENUMS[arg]:
            out.append(f"{where}: {sel.kind}.{arg} must be one of "
                       f"{sorted(_ENUMS[arg])}, got {val!r}")
    for r in _refs_in(list(sel.args.values())):
        if r.name not in bound:
            out.append(f"{where}: ${r.name} is not bound by any `per` or parameter")


def _check_relation(rel: Relation, where: str, bound: set[str], out: list[str]) -> None:
    if rel.kind == "count":
        sel = rel.args["of"]
        _check_selector(sel, f"{where}.of", bound, out)
        if sel.is_index:
            out.append(f"{where}.of: {sel.kind!r} is an index set, not variables -- "
                       f"count() needs a var selector ({sorted(VAR_SELECTORS)})")
        if rel.args["op"] not in OPS:
            out.append(f"{where}.op: must be one of {sorted(OPS)}, got {rel.args['op']!r}")
        k = rel.args["k"]
        if isinstance(k, Ref):
            if k.name not in bound:
                out.append(f"{where}.k: ${k.name} is not bound")
        elif not isinstance(k, int):
            out.append(f"{where}.k: must be an int or a $ref, got {k!r}")

    elif rel.kind == "iff":
        name = rel.args["name"]
        if not name.isidentifier():
            out.append(f"{where}.name: {name!r} is not a usable variable name")
        _check_relation(rel.args["of"], f"{where}.of", bound, out)

    else:
        for key, child in rel.args.items():
            if isinstance(child, Relation):
                _check_relation(child, f"{where}.{key}", bound, out)
            elif isinstance(child, list):
                for i, c in enumerate(child):
                    _check_relation(c, f"{where}.{key}[{i}]", bound, out)


def _check_statement(st: Statement, where: str, params: set[str], out: list[str]) -> None:
    bound = set(params)
    for i, b in enumerate(st.bindings):
        # A binding's domain may use names bound BEFORE it, not its own.
        _check_selector(b.domain, f"{where}.per[{i}].in", bound, out)
        if not b.domain.is_index:
            out.append(f"{where}.per[{i}].in: {b.domain.kind!r} is a var selector; "
                       f"`per` iterates an index set ({sorted(INDEX_SELECTORS)})")
        if b.var in bound:
            out.append(f"{where}.per[{i}]: ${b.var} shadows a name already bound")
        bound.add(b.var)
    _check_relation(st.assertion, f"{where}.assert", bound, out)


def check(spec: Spec) -> list[str]:
    """Every problem found, as human-readable strings. Empty means valid."""
    out: list[str] = []
    params = set(spec.params)
    for i, st in enumerate(spec.statements):
        _check_statement(st, f"statements[{i}]", params, out)
    return out


def check_or_raise(spec: Spec) -> None:
    problems = check(spec)
    if problems:
        from .terms import AlgebraError
        raise AlgebraError(f"{spec.id}: " + "; ".join(problems))
