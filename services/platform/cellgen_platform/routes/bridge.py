"""Bridge endpoints: experiment runs -> episodes (F9), dev-zone backlog (F10)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from cellgen_platform import bridge
from cellgen_platform.routes._common import P, call

router = APIRouter()


def _run_from_experiments(request: Request, run_id: str) -> dict:
    """The run record from the API's experiment service, flattened for import."""
    exps = getattr(request.app.state, "experiments", None)
    if exps is None:
        raise HTTPException(503, "實驗區沒有啟動，無法匯入 run")
    run = exps.run(run_id)
    if run is None:
        raise HTTPException(404, f"找不到 run {run_id}")
    if run.get("status") not in ("done", "failed"):
        raise HTTPException(409, f"run {run_id} 還沒跑完（{run.get('status')}），跑完才能匯入")
    return exps.bridge_record(run)


@router.post("/bridge/import-run/{run_id}")
def import_run(run_id: str, request: Request):
    p = P(request)
    bridge.ensure(p.db)
    row = p.db.one("SELECT episode_id FROM bridge_runs WHERE run_id=?", (run_id,))
    if row:
        return {"episode_id": row["episode_id"], "imported": False}
    record = _run_from_experiments(request, run_id)
    return {"episode_id": call(bridge.import_run, p, record), "imported": True}


@router.get("/bridge/runs")
def bridge_runs(request: Request, limit: int = 200, experiment_id: str | None = None):
    return {"runs": bridge.list_runs(P(request), limit=limit, experiment_id=experiment_id)}


@router.get("/bridge/best-known")
def best_known(request: Request):
    return {"best_known": bridge.best_known(P(request))}


@router.get("/devzone/backlog")
def devzone_backlog(request: Request):
    return {"items": bridge.devzone_backlog(P(request))}
