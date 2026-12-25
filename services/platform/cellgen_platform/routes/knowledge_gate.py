"""Explicit tier: the precision gate (F3) and attribution (F4), under /api/platform.

    GET  /knowledge/precision                 every action entry's precision, what is due, recent jobs
    POST /knowledge/precision/probe           {entry_id?, max_states?} -> {job_id, ...}; no entry_id: every due entry
    GET  /knowledge/precision/jobs/{job_id}   a probe job: status, result
    GET  /knowledge/precision/{entry_id}      {fired, correct, precision_lb, verified, probeable, probes: [...]}
    GET  /knowledge/attribution               ?entry_id=&episode_id= -> {rows, summary}
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cellgen_platform import precision as PR
from cellgen_platform.routes._common import P

router = APIRouter(tags=["knowledge"])


class ProbeIn(BaseModel):
    entry_id: str | None = None
    max_states: int = Field(6, ge=1, le=50)


@router.get("/knowledge/precision")
def precision_overview(request: Request):
    return PR.overview(P(request))


@router.post("/knowledge/precision/probe")
def precision_probe(request: Request, body: ProbeIn | None = None):
    body = body or ProbeIn()
    try:
        return PR.start_job(P(request), body.entry_id, body.max_states)
    except KeyError:
        raise HTTPException(404, "找不到這個條目") from None


@router.get("/knowledge/precision/jobs/{job_id}")
def precision_job(job_id: str):
    job = PR.get_job(job_id)
    if job is None:
        raise HTTPException(404, "找不到這個探針工作")
    return job


@router.get("/knowledge/precision/{entry_id}")
def precision_entry(entry_id: str, request: Request):
    try:
        return PR.entry_precision(P(request), entry_id)
    except KeyError:
        raise HTTPException(404, "找不到這個條目") from None


@router.get("/knowledge/attribution")
def attribution(request: Request, entry_id: str | None = None, episode_id: str | None = None,
                limit: int = 500):
    return P(request).knowledge.attribution(entry_id=entry_id, episode_id=episode_id,
                                            limit=max(1, min(int(limit), 5000)))
