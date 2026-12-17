"""Register an algebra spec as an ordinary constraint plugin.

The algebra does not need its own hook points. A spec compiles into
`inst.opt` at one of the five stages the plugin system already fires, so to
the rest of the engine an algebra constraint and a Python one are the same
kind of thing -- same registry, same manifest, same toggling, same reporting.

That is deliberate. The algebra has to earn its place one constraint at a
time, against the engine as it stands; a parallel mechanism would have meant
migrating everything at once to find out whether it works.

    from src.cellgen.algebra.plugin import register_dir
    register_dir("src/cellgen/algebra/specs")
"""
from __future__ import annotations

from pathlib import Path

from src.cellgen.plugins import registry

from .compile import compile_spec
from .terms import Spec
from .validate import check_or_raise


def register(spec: Spec) -> registry.ConstraintPlugin:
    """Make `spec` available under its own id, at the stage it declares."""
    check_or_raise(spec)

    def run(inst, params, _spec=spec):
        return compile_spec(_spec, inst, params)

    run.__name__ = spec.id
    run.__doc__ = spec.description or spec.canonical()

    decorated = registry.constraint(
        id=spec.id,
        stage=spec.stage,
        tech=list(spec.tech),
        params=dict(spec.params),
        description=spec.description or f"[algebra] {spec.canonical()}",
    )(run)
    return decorated


def register_file(path) -> registry.ConstraintPlugin:
    return register(Spec.load(path))


def register_dir(directory) -> list[registry.ConstraintPlugin]:
    """Register every ``*.json`` spec in `directory`, sorted for determinism."""
    out = []
    for p in sorted(Path(directory).glob("*.json")):
        out.append(register_file(p))
    return out
