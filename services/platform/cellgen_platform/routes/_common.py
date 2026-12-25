"""Shared helpers for endpoint modules (same as the ones in cellgen_platform.router)."""

from __future__ import annotations

from fastapi import HTTPException, Request

from cellgen_platform.service import ServiceError


def P(request: Request):
    p = getattr(request.app.state, "platform", None)
    if p is None:
        raise HTTPException(503, "platform not initialised")
    return p


def call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ServiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
