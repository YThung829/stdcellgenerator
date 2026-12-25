"""AG-UI endpoint (docs/agent-protocols.md) and the result-file downloads it links to.

* ``POST /api/platform/agui``       RunAgentInput -> text/event-stream of AG-UI events
* ``GET  /api/platform/agui/info``  agent description, modes, state schema, event names
* ``GET  /api/platform/episodes/{episode_id}/files``   the best layout's files
* ``GET  /api/platform/results/{event_id}/files/{kind}``  download one (res, var, png, log, gds, lef ...)
"""

from __future__ import annotations

import asyncio
import queue

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from cellgen_platform.protocols import agui as AGUI
from cellgen_platform.protocols import common as C
from cellgen_platform.routes._common import P, call

router = APIRouter(tags=["agent-protocols"])


@router.get("/agui/info")
def agui_info(request: Request):
    return AGUI.info(P(request))


@router.post("/agui")
async def agui_run(request: Request):
    p = P(request)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "請送 JSON（RunAgentInput）") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "請送 JSON 物件（RunAgentInput）")
    run = AGUI.AguiRun(p, body).start()

    async def stream():
        try:
            while True:
                try:
                    ev = await asyncio.to_thread(run.queue.get, True, 0.25)
                except queue.Empty:
                    if await request.is_disconnected():
                        break
                    continue
                if ev is None:
                    break
                yield AGUI.encode(ev)
        finally:
            # Normal end: harmless. Client gone: the agent stops at its next turn.
            run.stop.set()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/episodes/{episode_id}/files")
def episode_files(episode_id: str, request: Request):
    p = P(request)
    return {"episode_id": episode_id, "files": call(C.result_files, p, episode_id)}


@router.get("/results/{event_id}/files/{kind}")
def result_file(event_id: int, kind: str, request: Request):
    path = C.artifact_path(P(request), event_id, kind)
    if path is None:
        raise HTTPException(404, "找不到這個檔案")
    return FileResponse(path, media_type=C.FILE_MIME.get(kind, "application/octet-stream"), filename=path.name)
