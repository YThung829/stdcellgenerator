"""Constraint algebra: constraints as composable data instead of opaque code.

See :mod:`terms` for the shape and why it is that shape, and
``tools/constraint-algebra/`` for the measurement that chose the primitives.
"""
from src.cellgen.algebra.terms import (  # noqa: F401
    SCHEMA,
    AlgebraError,
    Binding,
    Ref,
    Relation,
    Selector,
    Spec,
    Statement,
    UNIMPLEMENTED,
)
from src.cellgen.algebra.validate import check, check_or_raise  # noqa: F401
