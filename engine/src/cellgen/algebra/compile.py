"""Emit CP-SAT constraints from a spec, through the same `inst.opt` a plugin uses.

Nothing here reaches past ``inst.opt``: an algebra constraint has exactly the
authority a hand-written one has, and no more. That matters for the agent
story -- an agent that composes specs cannot do anything a reviewer could not
have written by hand, which is the property that makes composition safe to
automate.

HOW A RELATION BECOMES A CONSTRAINT
-----------------------------------
``count`` is the only leaf that produces arithmetic. Everything else routes
it:

  * at the top of a statement, a ``count`` is simply Added;
  * under ``implies``, it is Added with ``OnlyEnforceIf`` on the condition --
    which is how the engine's own conditional rules are written (see
    ``routing.limit_gate_contact``, whose per-column branch on the gate-share
    variable was the worked example that shaped this);
  * under ``iff``, a fresh BoolVar is reified against it in both directions
    and hung off the instance by name, so later statements can refer to it.

``iff`` is the primitive the coverage experiment found missing from the
original proposal, and it blocks more constraints than the other five gaps
together. It is here first for that reason.

SOFT STATEMENTS
---------------
A soft statement reifies its relation and returns the literal with its
weight, rather than Adding it. Assembling those into the objective is the
caller's business -- this module never touches the objective, because the
objective is built once, late, and by the architecture.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from .terms import AlgebraError, Relation, Spec, Statement
from .resolve import Env, resolve_index, resolve_vars

# Where reified `iff` variables are kept on the instance. A dict rather than
# loose attributes so one getattr tells you everything the algebra defined.
REIFIED_ATTR = "algebra_vars"


@dataclass
class Emission:
    """What compiling a spec produced. Returned so callers can assert on it."""

    constraints: int = 0
    reified: int = 0
    soft: list = None          # [(literal, weight)] for the objective builder
    statements: int = 0

    def __post_init__(self):
        if self.soft is None:
            self.soft = []


def _sum_op(total, op: str, k: int):
    if op == "<=":
        return total <= k
    if op == ">=":
        return total >= k
    if op == "==":
        return total == k
    if op == "<":
        return total <= k - 1
    if op == ">":
        return total >= k + 1
    raise AlgebraError(f"unknown comparison {op!r}")


def _reified_store(inst) -> dict:
    store = getattr(inst, REIFIED_ATTR, None)
    if store is None:
        store = {}
        setattr(inst, REIFIED_ATTR, store)
    return store


def _as_literal(rel: Relation, inst, env: Env, where: str, out: Emission):
    """A BoolVar standing for `rel` being true. Used by implies/not/iff."""
    if rel.kind == "named_ref":                       # internal, see below
        return rel.args["var"]

    if rel.kind == "count":
        sel = rel.args["of"]
        if sel.kind == "named":
            got = resolve_vars(sel, inst, env, where)
            # A bare named() under a condition means "that variable is true".
            if rel.args["op"] == ">=" and env.deref(rel.args["k"], where) == 1 \
                    and len(got) == 1:
                return got[0]
        lit = inst.opt.NewBoolVar(f"alg_{where}")
        total = sum(resolve_vars(sel, inst, env, where))
        k = env.deref(rel.args["k"], where)
        inst.opt.Add(_sum_op(total, rel.args["op"], k)).OnlyEnforceIf(lit)
        inst.opt.Add(_negate(total, rel.args["op"], k)).OnlyEnforceIf(lit.Not())
        out.constraints += 2
        out.reified += 1
        return lit

    if rel.kind == "not":
        return _as_literal(rel.args["of"], inst, env, where + ".not", out).Not()

    if rel.kind in ("all_of", "any_of"):
        lits = [_as_literal(c, inst, env, f"{where}.{i}", out)
                for i, c in enumerate(rel.args["of"])]
        lit = inst.opt.NewBoolVar(f"alg_{where}_{rel.kind}")
        if rel.kind == "all_of":
            inst.opt.AddBoolAnd(lits).OnlyEnforceIf(lit)
            inst.opt.AddBoolOr([x.Not() for x in lits]).OnlyEnforceIf(lit.Not())
        else:
            inst.opt.AddBoolOr(lits).OnlyEnforceIf(lit)
            inst.opt.AddBoolAnd([x.Not() for x in lits]).OnlyEnforceIf(lit.Not())
        out.constraints += 2
        out.reified += 1
        return lit

    raise AlgebraError(f"{where}: {rel.kind!r} cannot be used as a condition")


def _negate(total, op: str, k: int):
    flip = {"<=": ">", ">=": "<", "==": "!=", "<": ">=", ">": "<="}[op]
    if flip == ">":
        return total >= k + 1
    if flip == "<":
        return total <= k - 1
    if flip == ">=":
        return total >= k
    if flip == "<=":
        return total <= k
    return total != k


def _emit(rel: Relation, inst, env: Env, where: str, out: Emission,
          guard=None) -> None:
    """Assert `rel` holds, optionally only when `guard` is true."""
    if rel.kind == "count":
        total = sum(resolve_vars(rel.args["of"], inst, env, f"{where}.of"))
        k = env.deref(rel.args["k"], where)
        if not isinstance(k, int):
            raise AlgebraError(f"{where}.k: resolved to {k!r}, which is not an int")
        ct = inst.opt.Add(_sum_op(total, rel.args["op"], k))
        if guard is not None:
            ct.OnlyEnforceIf(guard)
        out.constraints += 1
        return

    if rel.kind == "implies":
        cond = _as_literal(rel.args["if"], inst, env, f"{where}.if", out)
        combined = cond if guard is None else _and(inst, [guard, cond], out, where)
        _emit(rel.args["then"], inst, env, f"{where}.then", out, guard=combined)
        return

    if rel.kind == "iff":
        name = rel.args["name"]
        lit = _as_literal(rel.args["of"], inst, env, f"{where}.of", out)
        store = _reified_store(inst)
        key = (name, tuple(sorted(env.items())))
        if key in store:
            raise AlgebraError(f"{where}: iff name {name!r} already defined for {key[1]}")
        store[key] = lit
        env[name] = lit
        return

    if rel.kind == "all_of":
        for i, c in enumerate(rel.args["of"]):
            _emit(c, inst, env, f"{where}[{i}]", out, guard=guard)
        return

    if rel.kind in ("any_of", "not"):
        lit = _as_literal(rel, inst, env, where, out)
        ct = inst.opt.AddBoolOr([lit])
        if guard is not None:
            ct.OnlyEnforceIf(guard)
        out.constraints += 1
        return

    raise AlgebraError(f"{where}: cannot assert {rel.kind!r}")


def _and(inst, lits, out: Emission, where: str):
    lit = inst.opt.NewBoolVar(f"alg_{where}_and")
    inst.opt.AddBoolAnd(lits).OnlyEnforceIf(lit)
    inst.opt.AddBoolOr([x.Not() for x in lits]).OnlyEnforceIf(lit.Not())
    out.constraints += 2
    out.reified += 1
    return lit


def compile_statement(st: Statement, inst, params: dict, idx: int,
                      out: Emission) -> None:
    domains = []
    base = Env(params)
    for b in st.bindings:
        domains.append(b)

    def walk(i: int, env: Env):
        if i == len(domains):
            where = f"s{idx}" + "".join(f"_{k}{v}" for k, v in sorted(env.items())
                                        if isinstance(v, (int, str)))
            if st.strength == "soft":
                lit = _as_literal(st.assertion, inst, env, where, out)
                out.soft.append((lit, st.weight))
            else:
                _emit(st.assertion, inst, env, where, out)
            return
        b = domains[i]
        for value in resolve_index(b.domain, inst, env, f"s{idx}.per[{i}]"):
            child = Env(env)
            child[b.var] = value
            walk(i + 1, child)

    walk(0, base)
    out.statements += 1


def compile_spec(spec: Spec, inst, params: dict | None = None) -> Emission:
    """Build `spec` into `inst.opt`. Returns what it emitted."""
    from .validate import check_or_raise
    check_or_raise(spec)

    merged = dict(spec.params)
    merged.update(params or {})
    out = Emission()
    if hasattr(inst.opt, "log_comment"):
        inst.opt.log_comment(f"[algebra] {spec.id}: {spec.description or spec.canonical()}")
    for i, st in enumerate(spec.statements):
        compile_statement(st, inst, merged, i, out)
    return out
