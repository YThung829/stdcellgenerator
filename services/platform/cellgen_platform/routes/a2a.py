"""A2A endpoints (docs/agent-protocols.md).

* ``GET  /.well-known/agent-card.json``  (server root, via ``root_router``)
* ``GET  /api/platform/a2a/agent-card.json``  (same card, under the API prefix)
* ``POST /api/platform/a2a``  JSON-RPC 2.0: message/send, message/stream (SSE), tasks/get, tasks/cancel
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from cellgen_platform.protocols import a2a as A2A
from cellgen_platform.routes._common import P

router = APIRouter(tags=["agent-protocols"])
root_router = APIRouter(tags=["agent-protocols"])


@root_router.get("/.well-known/agent-card.json")
def well_known_card(request: Request):
    return A2A.agent_card(P(request))


@router.get("/a2a/agent-card.json")
def card(request: Request):
    return A2A.agent_card(P(request))


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


_END = object()


@router.post("/a2a")
async def a2a_rpc(request: Request):
    p = P(request)
    try:
        body = json.loads(await request.body())
    except ValueError:
        return JSONResponse(A2A._err(None, A2A.PARSE_ERROR, "Invalid JSON payload"))
    out = await asyncio.to_thread(A2A.handle, p, body, _base_url(request))
    if not (isinstance(out, tuple) and out[0] == "stream"):
        return JSONResponse(out)
    gone = {"flag": False}
    gen = out[1](lambda: gone["flag"])

    async def sse():
        try:
            while True:
                item = await asyncio.to_thread(next, gen, _END)
                if item is _END:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n"
                if await request.is_disconnected():
                    break
        finally:
            gone["flag"] = True
            try:
                gen.close()
            except ValueError:      # still running in its thread; it sees the flag and ends
                pass

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
