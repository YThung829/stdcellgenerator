"""The constraint algebra: what a building block is, and how they compose.

A constraint written in this algebra is data, not code. That is the whole
point -- data can be validated, canonicalised, deduplicated, diffed, and
enumerated for action masking, none of which is possible for the opaque
Python function a `@constraint` plugin is today.

    statement ::= per(bindings) -> assert(relation)   [hard | soft(weight)]

The shape was not invented. ``tools/constraint-algebra/`` rewrote all 50 of
the engine's apply()-gated built-ins into it and measured what was needed:
36 belong to the rule layer, 20 of those compose with the primitives here,
and the remaining 16 are blocked by six named primitives. The other 14 are
model skeleton (flow conservation, arc/edge linking, tree structure) or not
constraints at all (variable creation, domain pruning, objective bounds) --
those are deliberately out of scope, which is what keeps this small.

TWO KINDS OF SELECTOR
---------------------
Conflating them is the easiest way to get this wrong, so they are separate
types here:

  * An INDEX set (``tiers``, ``cols``, ``rows``, ``layers``) is an iteration
    domain. It names things, and ``per`` binds one at a time.
  * A VAR set (``edges``, ``vias``, ``named``) resolves to CP-SAT BoolVars.
    It is what ``count`` counts.

``count(cols(...))`` is therefore a type error, caught by validation rather
than at solve time.

REFERENCES
----------
``"$name"`` refers to a value bound by an enclosing ``per``, or to a plugin
parameter. Resolution happens in :mod:`resolve`; this module only records
that a reference was made, and validation checks every one is bound.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

SCHEMA = "smtcell/constraint-algebra@1"

# Index selectors: iteration domains. Value is the set of keyword arguments
# each accepts; validation rejects anything else, so a typo is an error
# rather than a silently ignored filter.
INDEX_SELECTORS: dict[str, set[str]] = {
    "tiers": set(),
    "cols": {"layer", "parity"},
    "rows": {"layer", "parity"},
    "layers": {"kind", "dir"},
}

# Var selectors: resolve to BoolVars.
VAR_SELECTORS: dict[str, set[str]] = {
    "edges": {"layer", "row", "col", "dir", "cross_layer", "match"},
    "vias": {"tier", "col", "row", "rows"},
    "named": {"container", "key"},
}

RELATIONS = {"count", "implies", "iff", "all_of", "any_of", "not"}
OPS = {"<=", ">=", "==", "<", ">"}
PARITIES = {"gate", "sd", "any"}
# An edge ALONG col 3 has both endpoints there; an edge TOUCHING col 3 has
# either. A horizontal edge from col 3 to col 4 touches but does not lie
# along, so the two differ and picking the wrong one silently selects the
# wrong set. The engine's boundary bans mean "touch"; most other rules mean
# "along", which is why that is the default.
MATCHES = {"along", "touch"}
DIRECTIONS = {"H", "V"}
LAYER_KINDS = {"metal", "via", "placement", "virtual"}

# Primitives the coverage experiment found missing. Declared so a spec that
# needs one fails with its name rather than a parse error, and so the gap is
# visible in the code instead of only in the report.
UNIMPLEMENTED: dict[str, str] = {
    "segment_end": "選出線段端點；EOL 與 pin extension 需要",
    "run_length": "連續線段長度下限（MAR）；count 數個數，數不了長度",
    "lex_leq": "擺放序列的字典序比較，用於對稱破除",
    "sliding_window": "「連續 X 欄上成立」的滑動視窗",
    "entry_point": "net 從哪個節點進入 pin",
}


class AlgebraError(Exception):
    """A spec is malformed, or asks for a primitive that does not exist yet."""


@dataclass(frozen=True)
class Ref:
    """``"$col"`` -- a value bound by an enclosing ``per``, or a parameter."""

    name: str

    def __str__(self) -> str:
        return f"${self.name}"


def parse_value(v: Any) -> Any:
    """Turn ``"$x"`` into a :class:`Ref`, leave everything else alone."""
    if isinstance(v, str) and v.startswith("$"):
        return Ref(v[1:])
    if isinstance(v, list):
        return [parse_value(x) for x in v]
    return v


def unparse_value(v: Any) -> Any:
    if isinstance(v, Ref):
        return str(v)
    if isinstance(v, list):
        return [unparse_value(x) for x in v]
    return v


@dataclass(frozen=True)
class Selector:
    """One ``{kind: {args}}`` selector, index or var."""

    kind: str
    args: dict[str, Any] = field(default_factory=dict)

    @property
    def is_index(self) -> bool:
        return self.kind in INDEX_SELECTORS

    @property
    def is_var(self) -> bool:
        return self.kind in VAR_SELECTORS

    @staticmethod
    def from_json(d: Any, where: str) -> "Selector":
        if not isinstance(d, dict) or len(d) != 1:
            raise AlgebraError(
                f"{where}: a selector is exactly one {{kind: {{args}}}} pair, got {d!r}")
        kind, args = next(iter(d.items()))
        if not isinstance(args, dict):
            raise AlgebraError(f"{where}: selector {kind!r} takes a dict of args, got {args!r}")
        return Selector(kind, {k: parse_value(v) for k, v in args.items()})

    def to_json(self) -> dict:
        return {self.kind: {k: unparse_value(v) for k, v in self.args.items()}}

    def canonical(self) -> str:
        inner = ",".join(f"{k}={unparse_value(self.args[k])!r}" for k in sorted(self.args))
        return f"{self.kind}({inner})"


@dataclass(frozen=True)
class Binding:
    """``{"var": "col", "in": {...}}`` -- one loop of a ``per``."""

    var: str
    domain: Selector

    @staticmethod
    def from_json(d: Any, where: str) -> "Binding":
        if not isinstance(d, dict) or "var" not in d or "in" not in d:
            raise AlgebraError(f"{where}: a binding needs 'var' and 'in', got {d!r}")
        return Binding(str(d["var"]), Selector.from_json(d["in"], f"{where}.in"))

    def to_json(self) -> dict:
        return {"var": self.var, "in": self.domain.to_json()}

    def canonical(self) -> str:
        return f"{self.var}:{self.domain.canonical()}"


@dataclass(frozen=True)
class Relation:
    """A relation node. ``args`` holds its children, already parsed."""

    kind: str
    args: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def from_json(d: Any, where: str) -> "Relation":
        if not isinstance(d, dict) or len(d) != 1:
            raise AlgebraError(
                f"{where}: a relation is exactly one {{kind: {{...}}}} pair, got {d!r}")
        kind, body = next(iter(d.items()))

        if kind in UNIMPLEMENTED:
            raise AlgebraError(
                f"{where}: primitive {kind!r} is not implemented yet "
                f"({UNIMPLEMENTED[kind]}). See tools/constraint-algebra/README.md.")
        if kind not in RELATIONS:
            raise AlgebraError(
                f"{where}: unknown relation {kind!r}; known: {sorted(RELATIONS)}")
        if not isinstance(body, dict):
            raise AlgebraError(f"{where}: relation {kind!r} takes a dict, got {body!r}")

        args: dict[str, Any] = {}
        if kind == "count":
            for req in ("of", "op", "k"):
                if req not in body:
                    raise AlgebraError(f"{where}.count: missing {req!r}")
            args["of"] = Selector.from_json(body["of"], f"{where}.count.of")
            args["op"] = body["op"]
            args["k"] = parse_value(body["k"])
        elif kind == "implies":
            for req in ("if", "then"):
                if req not in body:
                    raise AlgebraError(f"{where}.implies: missing {req!r}")
            args["if"] = Relation.from_json(body["if"], f"{where}.implies.if")
            args["then"] = Relation.from_json(body["then"], f"{where}.implies.then")
        elif kind == "iff":
            for req in ("name", "of"):
                if req not in body:
                    raise AlgebraError(f"{where}.iff: missing {req!r}")
            args["name"] = str(body["name"])
            args["of"] = Relation.from_json(body["of"], f"{where}.iff.of")
        elif kind == "not":
            if "of" not in body:
                raise AlgebraError(f"{where}.not: missing 'of'")
            args["of"] = Relation.from_json(body["of"], f"{where}.not.of")
        else:  # all_of / any_of
            items = body.get("of")
            if not isinstance(items, list) or not items:
                raise AlgebraError(f"{where}.{kind}: 'of' must be a non-empty list")
            args["of"] = [Relation.from_json(x, f"{where}.{kind}.of[{i}]")
                          for i, x in enumerate(items)]
        return Relation(kind, args)

    def to_json(self) -> dict:
        out: dict[str, Any] = {}
        for k, v in self.args.items():
            if isinstance(v, (Relation, Selector)):
                out[k] = v.to_json()
            elif isinstance(v, list):
                out[k] = [x.to_json() for x in v]
            else:
                out[k] = unparse_value(v)
        return {self.kind: out}

    def canonical(self) -> str:
        parts = []
        for k in sorted(self.args):
            v = self.args[k]
            if isinstance(v, (Relation, Selector)):
                parts.append(f"{k}={v.canonical()}")
            elif isinstance(v, list):
                # all_of/any_of are commutative, so sort for a stable form.
                parts.append(f"{k}=[{','.join(sorted(x.canonical() for x in v))}]")
            else:
                parts.append(f"{k}={unparse_value(v)!r}")
        return f"{self.kind}({','.join(parts)})"

    def walk(self):
        yield self
        for v in self.args.values():
            if isinstance(v, Relation):
                yield from v.walk()
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, Relation):
                        yield from x.walk()


@dataclass(frozen=True)
class Statement:
    """``per(bindings) -> assert(relation)``, hard or soft."""

    bindings: tuple[Binding, ...]
    assertion: Relation
    strength: str = "hard"
    weight: int | None = None
    note: str = ""

    @staticmethod
    def from_json(d: Any, where: str) -> "Statement":
        if not isinstance(d, dict):
            raise AlgebraError(f"{where}: a statement must be a dict, got {d!r}")
        if "assert" not in d:
            raise AlgebraError(f"{where}: missing 'assert'")
        raw = d.get("per", [])
        if not isinstance(raw, list):
            raise AlgebraError(f"{where}.per: must be a list of bindings")
        strength = d.get("strength", "hard")
        if strength not in ("hard", "soft"):
            raise AlgebraError(f"{where}.strength: must be 'hard' or 'soft', got {strength!r}")
        weight = d.get("weight")
        if strength == "soft" and not isinstance(weight, int):
            raise AlgebraError(f"{where}: soft statements need an integer 'weight'")
        if strength == "hard" and weight is not None:
            raise AlgebraError(f"{where}: a hard statement must not carry a 'weight'")
        return Statement(
            bindings=tuple(Binding.from_json(b, f"{where}.per[{i}]")
                           for i, b in enumerate(raw)),
            assertion=Relation.from_json(d["assert"], f"{where}.assert"),
            strength=strength, weight=weight, note=str(d.get("note", "")),
        )

    def to_json(self) -> dict:
        out: dict[str, Any] = {}
        if self.bindings:
            out["per"] = [b.to_json() for b in self.bindings]
        out["assert"] = self.assertion.to_json()
        if self.strength != "hard":
            out["strength"] = self.strength
            out["weight"] = self.weight
        if self.note:
            out["note"] = self.note
        return out

    def canonical(self) -> str:
        per = ";".join(b.canonical() for b in self.bindings)
        tail = self.strength if self.strength == "hard" else f"soft({self.weight})"
        return f"per[{per}]->{self.assertion.canonical()}@{tail}"


@dataclass(frozen=True)
class Spec:
    """One constraint, expressed in the algebra. The unit a plugin wraps."""

    id: str
    stage: str
    tech: tuple[str, ...]
    statements: tuple[Statement, ...]
    params: dict = field(default_factory=dict)
    description: str = ""

    @staticmethod
    def from_json(d: Any, where: str = "<spec>") -> "Spec":
        if not isinstance(d, dict):
            raise AlgebraError(f"{where}: a spec must be a dict")
        got = d.get("schema")
        if got != SCHEMA:
            raise AlgebraError(f"{where}: schema must be {SCHEMA!r}, got {got!r}")
        for req in ("id", "stage", "tech", "statements"):
            if req not in d:
                raise AlgebraError(f"{where}: missing {req!r}")
        stmts = d["statements"]
        if not isinstance(stmts, list) or not stmts:
            raise AlgebraError(f"{where}.statements: must be a non-empty list")
        tech = d["tech"]
        if not isinstance(tech, list) or not tech:
            raise AlgebraError(f"{where}.tech: must be a non-empty list")
        return Spec(
            id=str(d["id"]), stage=str(d["stage"]), tech=tuple(tech),
            statements=tuple(Statement.from_json(s, f"{where}.statements[{i}]")
                             for i, s in enumerate(stmts)),
            params=dict(d.get("params", {})),
            description=str(d.get("description", "")),
        )

    @staticmethod
    def load(path) -> "Spec":
        from pathlib import Path
        p = Path(path)
        return Spec.from_json(json.loads(p.read_text(encoding="utf-8")), p.name)

    def to_json(self) -> dict:
        out = {"schema": SCHEMA, "id": self.id, "stage": self.stage,
               "tech": list(self.tech)}
        if self.params:
            out["params"] = self.params
        if self.description:
            out["description"] = self.description
        out["statements"] = [s.to_json() for s in self.statements]
        return out

    def canonical(self) -> str:
        """Identity by MEANING, not by name.

        Two specs with different ids but the same canonical form are the same
        constraint -- which is how an agent's "new" rule gets recognised as one
        the library already has.
        """
        return " & ".join(s.canonical() for s in self.statements)
