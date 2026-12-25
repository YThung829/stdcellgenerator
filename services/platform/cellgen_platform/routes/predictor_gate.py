"""Implicit brain: promotion gate and calibration (docs/flywheel-design.md F5, F6).

The older predictor endpoints stay in cellgen_platform.router and only gained
fields: ``GET /predictor`` (per version ``status, eval, promoted_at, active``;
``active_version``, ``gate``, ``retrain``), ``POST /predictor/train`` (the gate
decision: ``version, status, reason, metrics``) and ``GET /predictor/rank/{id}``
(``version``).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from cellgen_platform.routes._common import P, call

router = APIRouter()


@router.post("/predictor/promote/{version}")
def predictor_promote(version: int, request: Request):
    """Manual override: make ``version`` the active one (a promotion recorded with reason "manual")."""
    return call(P(request).predictor.promote, version, "manual")


@router.get("/predictor/calibration")
def predictor_calibration(request: Request, recent: int = 20):
    """Predicted vs realized change for the moves agents made after seeing a ranking."""
    return P(request).predictor.calibration(recent=recent)


@router.get("/predictor/retrain")
def predictor_retrain_status(request: Request, min_new: int | None = None):
    """New samples since the last training run, and whether a retrain is due."""
    return P(request).predictor.retrain_status(min_new)
