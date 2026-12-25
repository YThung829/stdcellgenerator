"""Flywheel, conformance check, promotions and readiness endpoints (docs/flywheel-design.md §4).

    GET  /flywheel/status            every flow F1..F13, queue, promotions, paused
    POST /flywheel/tick {stages?}    run due (or named) stages now; returns when done
    POST /flywheel/pause | /resume
    GET  /check                      invariant report
    GET  /promotions?kind=&limit=    {promotions: [...]}
    GET  /health/ready               {ready, components: {name: {ok, message, fix}}}
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from cellgen_platform import check as C
from cellgen_platform import promotions
from cellgen_platform.flywheel import readiness
from cellgen_platform.routes._common import P, call

router = APIRouter(tags=["flywheel"])


def _wheel(request: Request):
    w = getattr(P(request), "flywheel", None)
    if w is None:
        raise HTTPException(503, "飛輪沒有接上")
    return w


class TickIn(BaseModel):
    stages: list[str] | None = None


@router.get("/flywheel/status")
def flywheel_status(request: Request):
    return _wheel(request).status()


@router.post("/flywheel/tick")
def flywheel_tick(request: Request, body: TickIn | None = None):
    return call(_wheel(request).tick, (body.stages if body else None) or None)


@router.post("/flywheel/pause")
def flywheel_pause(request: Request):
    return _wheel(request).pause()


@router.post("/flywheel/resume")
def flywheel_resume(request: Request):
    return _wheel(request).resume()


@router.get("/check")
def conformance(request: Request):
    p = P(request)
    report = C.run(p.db, p.settings.data_dir, settings=p.settings)
    w = getattr(p, "flywheel", None)
    if w is not None:
        w.last_check = report
    return report


@router.get("/promotions")
def promotions_list(request: Request, kind: str | None = None, subject: str | None = None,
                    limit: int = Query(100, ge=1, le=1000)):
    return {"promotions": promotions.recent(P(request).db, kind=kind or None, subject=subject or None,
                                            limit=limit)}


@router.get("/health/ready")
def health_ready(request: Request):
    return readiness(P(request), experiments=getattr(request.app.state, "experiments", None))
