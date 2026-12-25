"""Weight tier endpoints (docs/flywheel-design.md §4, F7), mounted under /api/platform."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cellgen_platform.routes._common import P, call

router = APIRouter()


def W(request: Request):
    from cellgen_platform.weights import registry
    return registry(P(request))


class ExportIn(BaseModel):
    include_recovery: bool = True
    name: str | None = None
    include_synth: bool = True


class TrainIn(BaseModel):
    name: str = "ft"
    base: str | None = None
    dataset: str | None = Field(None, description="SFT export name; default: the latest, or a new export")
    max_steps: int | None = None
    epochs: float | None = None
    limit: int | None = None
    lr: float | None = None
    max_seq_len: int | None = None
    grad_accum: int | None = None


class ServeIn(BaseModel):
    method: str | None = Field(None, description="ollama (default) or hf")


class EvalIn(BaseModel):
    n: int = 10
    activate_if_pass: bool = False


@router.get("/weights")
def weights_status(request: Request):
    return call(W(request).summary)


@router.post("/weights/export")
def weights_export(request: Request, body: ExportIn | None = None):
    body = body or ExportIn()
    man = call(W(request).export, include_recovery=body.include_recovery, name=body.name,
               include_synth=body.include_synth)
    return {"records": man["records"], "path": man["path"], "manifest": man}


@router.post("/weights/train")
def weights_train(request: Request, body: TrainIn | None = None):
    body = body or TrainIn()
    kw = {k: v for k, v in body.model_dump().items() if v is not None and k not in ("name", "base", "dataset")}
    out = call(W(request).train, body.name, body.dataset, body.base, **kw)
    return {"job_id": out["job_id"], "version": out["version"]}


@router.get("/weights/jobs/{job_id}")
def weights_job(job_id: str, request: Request, lines: int = 30):
    return call(lambda: W(request).jobs.get(job_id).view(lines=max(1, min(lines, 500))))


@router.post("/weights/jobs/{job_id}/stop")
def weights_job_stop(job_id: str, request: Request):
    return {"stopped": call(W(request).jobs.stop, job_id)}


@router.post("/weights/deactivate")
def weights_deactivate(request: Request):
    prev = call(W(request).deactivate)
    return {"deactivated": prev, "active_model": None, "message": "已改回基礎模型"}


@router.post("/weights/{version}/serve")
def weights_serve(version: str, request: Request, body: ServeIn | None = None):
    w = W(request)
    job = call(w.serve_async, version, (body or ServeIn()).method)
    return {"job_id": job.id, "version": version, "status": "serving", "message": "部署中，完成後會檢查一次工具呼叫"}


@router.post("/weights/{version}/activate")
def weights_activate(version: str, request: Request):
    row = call(W(request).activate, version)
    return {"version": version, "active_model": row["ollama_model"], "status": row["status"],
            "message": f"之後 agent 會用 {row['ollama_model']}"}


@router.post("/weights/{version}/eval")
def weights_eval(version: str, request: Request, body: EvalIn | None = None):
    body = body or EvalIn()
    if body.n < 1:
        raise HTTPException(400, "n 至少要 1")
    job = call(W(request).evaluate_async, version, body.n, body.activate_if_pass)
    return {"job_id": job.id, "version": version, "status": "evaluating"}


@router.get("/weights/{version}")
def weights_version(version: str, request: Request):
    return call(W(request).get, version)
