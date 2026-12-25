"""HTTP surface of the platform, mounted at ``/api/platform``.

Plain ``def`` endpoints on purpose: FastAPI runs them in its threadpool, so a
solve that takes a minute blocks a worker thread, not the event loop.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from cellgen_platform import actions as A
from cellgen_platform import datasets as D
from cellgen_platform import explore as X
from cellgen_platform.agent import LocalAgent, ScriptedPolicy
from cellgen_platform.db import loads
from cellgen_platform.modelconfig import SOLVER_OPTIONS
from cellgen_platform.service import OPERATORS, ServiceError

router = APIRouter(prefix="/api/platform", tags=["platform"])


def P(request: Request):
    p = getattr(request.app.state, "platform", None)
    if p is None:
        raise HTTPException(503, "platform not initialised")
    return p


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ServiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# --------------------------------------------------------------------- meta
@router.get("/meta")
def meta(request: Request):
    p = P(request)
    return {"actions": [a.describe() for a in A.REGISTRY.values()], "operators": OPERATORS,
            "presets": p.presets(), "solver_options": SOLVER_OPTIONS,
            "versions": p.service.versions, "llm": {"base_url": p.settings.llm_base_url,
                                                    "model": p.settings.llm_model},
            "defaults": {"time_limit": p.settings.default_time_limit, "seed": p.settings.default_seed}}


@router.get("/stats")
def stats(request: Request):
    db = P(request).db
    q = lambda sql: db.query(sql)  # noqa: E731
    return {
        "episodes_by_operator": q("SELECT operator, COUNT(*) AS n FROM episodes GROUP BY operator"),
        "episodes_by_status": q("SELECT status, COUNT(*) AS n FROM episodes GROUP BY status"),
        "events": db.one("SELECT COUNT(*) AS n FROM events")["n"],
        "solves": db.one("SELECT COUNT(*) AS n FROM results WHERE status != 'QUERY'")["n"],
        "messages": db.one("SELECT COUNT(*) AS n FROM messages")["n"],
        "playbook": q("SELECT status, COUNT(*) AS n FROM playbook GROUP BY status"),
        "cases": db.one("SELECT COUNT(*) AS n FROM cases")["n"],
        "model_gaps": db.one("SELECT COUNT(*) AS n FROM model_gaps WHERE resolved=0")["n"],
        "overrides": db.one("SELECT COUNT(*) AS n FROM events WHERE kind='override'")["n"],
        "recent": q("SELECT v.episode_id, v.seq, v.ts, v.operator, v.kind, v.action, r.status, r.objective"
                    " FROM events v LEFT JOIN results r ON r.event_id=v.id ORDER BY v.id DESC LIMIT 15"),
    }


@router.get("/cells")
def cells(request: Request, preset: str = "FinFET_4T_SH", netlist_id: str | None = None):
    return {"cells": _call(P(request).cells, preset, netlist_id)}


class NetlistIn(BaseModel):
    text: str
    name: str = ""
    confidential: bool = True


@router.get("/netlists")
def netlists(request: Request):
    return {"netlists": P(request).service.list_netlists()}


@router.post("/netlists", status_code=201)
def upload_netlist(body: NetlistIn, request: Request):
    return _call(P(request).service.save_netlist, body.text, body.name, body.confidential)


# ----------------------------------------------------------------- episodes
class EpisodeIn(BaseModel):
    task: str = ""
    goal: str = ""
    operator: str = "human"
    config: dict = Field(default_factory=dict)
    split: str = "train"
    confidential: bool = False
    tags: list[str] = Field(default_factory=list)


class ActionIn(BaseModel):
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    operator: str = "human"
    note: str = ""


class OverrideIn(BaseModel):
    rejected: dict
    chosen: dict | None = None
    note: str = ""


class CloseIn(BaseModel):
    outcome: str = "abandoned"
    summary: str = ""


@router.get("/episodes")
def list_episodes(request: Request, status: str | None = None, operator: str | None = None, limit: int = 200):
    return {"episodes": P(request).service.list_episodes(limit, status, operator)}


@router.post("/episodes", status_code=201)
def create_episode(body: EpisodeIn, request: Request):
    return _call(P(request).service.create_episode, **body.model_dump())


@router.get("/episodes/{episode_id}")
def get_episode(episode_id: str, request: Request):
    p = P(request)
    ep = _call(p.service.episode, episode_id, full=True)
    ep["progress"] = p.service.progress.get(episode_id)
    return ep


@router.post("/episodes/{episode_id}/actions")
def execute(episode_id: str, body: ActionIn, request: Request):
    return _call(P(request).service.execute, episode_id, body.action, body.params, body.operator, body.note)


@router.post("/episodes/{episode_id}/override")
def override(episode_id: str, body: OverrideIn, request: Request):
    return _call(P(request).service.override, episode_id, body.rejected, body.chosen, "human", body.note)


@router.post("/episodes/{episode_id}/note")
def note(episode_id: str, body: dict, request: Request):
    return _call(P(request).service.note, episode_id, body.get("text", ""))


@router.post("/episodes/{episode_id}/take-over")
def take_over(episode_id: str, request: Request):
    return _call(P(request).service.take_over, episode_id)


@router.post("/episodes/{episode_id}/close")
def close(episode_id: str, body: CloseIn, request: Request):
    return _call(P(request).service.close, episode_id, body.outcome, body.summary)


@router.post("/episodes/{episode_id}/relabel")
def relabel(episode_id: str, body: dict, request: Request):
    return _call(P(request).service.relabel, episode_id, body.get("hindsight_goal", ""))


@router.post("/episodes/{episode_id}/split")
def split(episode_id: str, body: dict, request: Request):
    return _call(P(request).service.set_split, episode_id, body.get("split", "train"))


@router.post("/episodes/{episode_id}/replay")
def replay(episode_id: str, request: Request):
    return _call(P(request).service.replay, episode_id)


@router.get("/events/{event_id}/layout")
def event_layout(event_id: int, request: Request):
    row = P(request).db.one("SELECT layout FROM results WHERE event_id=?", (event_id,))
    if not row or not row["layout"]:
        raise HTTPException(404, "no layout for this event")
    return loads(row["layout"])


@router.get("/events/{event_id}/image")
def event_image(event_id: int, request: Request):
    row = P(request).db.one("SELECT artifacts FROM results WHERE event_id=?", (event_id,))
    png = (loads(row["artifacts"], {}) if row else {}).get("png")
    if not png or not Path(png).is_file():
        raise HTTPException(404, "no image")
    return FileResponse(png, media_type="image/png")


# -------------------------------------------------------------------- agent
class AgentIn(BaseModel):
    episode_id: str | None = None
    task: str = "Find a verified layout with the lowest objective you can reach."
    config: dict = Field(default_factory=dict)
    policy: str = "llm"          # llm | scripted
    model: str | None = None
    max_steps: int = 12
    use_explicit: bool = True
    use_implicit: bool = True


@router.get("/agent/ping")
def agent_ping(request: Request, model: str | None = None):
    return P(request).chat_client(model).ping()


@router.post("/agent/runs", status_code=201)
def start_agent(body: AgentIn, request: Request):
    p = P(request)
    if body.episode_id:
        ep = _call(p.service.episode, body.episode_id)
        if ep["status"] != "open":
            raise HTTPException(409, "episode is closed")
        eid, task = ep["id"], ep["task"] or body.task
    else:
        ep = _call(p.service.create_episode, task=body.task, operator="local_model", config=body.config)
        eid, task = ep["id"], body.task
    model = body.model or p.settings.llm_model
    if body.policy == "scripted":
        def target(run, should_stop):
            ScriptedPolicy(epsilon=p.settings.explore_epsilon).run(
                p.service, eid, p.predictor, on_step=run.log.append, should_stop=should_stop)
            if should_stop():
                p.service.take_over(eid)
        model = "scripted"
    else:
        agent = LocalAgent(p.service, p.knowledge, p.predictor, p.chat_client(model), max_steps=body.max_steps,
                           epsilon=p.settings.explore_epsilon, use_explicit=body.use_explicit,
                           use_implicit=body.use_implicit)

        def target(run, should_stop):
            # Stopping from the workbench hands the open episode to the person
            # who pressed stop; it is not an abandonment.
            agent.run(eid, task, run, should_stop, close_on_stop=False)
            if should_stop():
                p.service.take_over(eid)
    run = p.agents.start(eid, model, target)
    return run.view()


@router.get("/agent/runs")
def agent_runs(request: Request):
    return {"runs": [r.view() for r in sorted(P(request).agents.runs.values(), key=lambda r: -r.started_at)]}


@router.get("/agent/runs/{run_id}")
def agent_run(run_id: str, request: Request):
    run = P(request).agents.runs.get(run_id)
    if not run:
        raise HTTPException(404, "no such run")
    return run.view()


@router.post("/agent/runs/{run_id}/stop")
def stop_agent(run_id: str, request: Request):
    return {"stopped": P(request).agents.stop(run_id)}


@router.get("/agent/brief/{episode_id}")
def agent_brief(episode_id: str, request: Request):
    p = P(request)
    agent = LocalAgent(p.service, p.knowledge, p.predictor, p.chat_client())
    return PlainTextResponse(_call(agent.brief, episode_id))


# ------------------------------------------------------------ explicit brain
@router.get("/knowledge/search")
def knowledge_search(request: Request, q: str, limit: int = 10, episode_id: str | None = None):
    p = P(request)
    st = p.service.state(episode_id) if episode_id else None
    return p.knowledge.query(q, limit, st)


@router.get("/knowledge/playbook")
def playbook(request: Request):
    # Each entry carries fired, correct, precision, precision_lb, verified, data_class, probed_at.
    k = P(request).knowledge
    return {"entries": k.playbook(), "threshold": k.threshold, "gate": k.gate_info()}


class EntryEdit(BaseModel):
    advice: str | None = None
    status: str | None = None


@router.patch("/knowledge/playbook/{entry_id}")
def edit_entry(entry_id: str, body: EntryEdit, request: Request):
    return _call(P(request).knowledge.edit_entry, entry_id, advice=body.advice, status=body.status)


@router.get("/knowledge/playbook/{entry_id}/log")
def entry_log(entry_id: str, request: Request):
    rows = P(request).db.query("SELECT * FROM playbook_log WHERE entry_id=? ORDER BY id", (entry_id,))
    for r in rows:
        r["detail"] = loads(r["detail"], {})
    return {"log": rows}


@router.get("/knowledge/wiki")
def wiki_tree(request: Request):
    return {"pages": P(request).knowledge.wiki_tree()}


@router.get("/knowledge/wiki/{path:path}")
def wiki_page(path: str, request: Request):
    return PlainTextResponse(_call(P(request).knowledge.read_page, path))


@router.put("/knowledge/wiki/{path:path}")
def wiki_write(path: str, body: dict, request: Request):
    _call(P(request).knowledge.write_page, path, body.get("body", ""))
    return {"saved": path}


@router.get("/knowledge/rules")
def rules(request: Request):
    p = P(request)
    return {"rules": p.rules(), "blocks": [{k: v for k, v in b.items() if k != "source"} for b in p.blocks.list()]}


@router.get("/knowledge/blocks/{block_id}")
def block_source(block_id: str, request: Request):
    for b in P(request).blocks.list():
        if b["id"] == block_id:
            return b
    raise HTTPException(404, "no such block")


@router.get("/knowledge/cases")
def cases(request: Request):
    rows = P(request).db.query("SELECT episode_id, created_at, cell, preset, summary, actions, outcome, improvement"
                               " FROM cases ORDER BY created_at DESC LIMIT 200")
    for r in rows:
        r["actions"] = loads(r["actions"], [])
    return {"cases": rows}


@router.get("/knowledge/gaps")
def gaps(request: Request):
    return {"gaps": P(request).db.query("SELECT * FROM model_gaps ORDER BY id DESC LIMIT 200")}


@router.post("/knowledge/lint")
def lint(request: Request):
    p = P(request)
    return p.knowledge.lint(p.service)


class ReflectBody(BaseModel):
    epochs: int = 1
    limit: int | None = None


@router.post("/knowledge/reflect")
def reflect_offline(body: ReflectBody, request: Request):
    """ACE offline adaptation over closed train episodes (needs LLM_REFLECTOR=1)."""
    p = P(request)
    if p.knowledge.llm is None:
        raise HTTPException(409, "the reflector model is off; start the API with LLM_REFLECTOR=1")
    return _call(p.knowledge.reflect_offline, p.service, epochs=body.epochs, limit=body.limit)


@router.post("/knowledge/refine")
def refine(request: Request):
    """Grow-and-refine now: merge near-duplicate insights, retire dead weight over the cap."""
    p = P(request)
    out = p.knowledge.refine(force=True)
    p.knowledge.reindex()
    return out


@router.post("/knowledge/ingest/{episode_id}")
def ingest(episode_id: str, request: Request):
    p = P(request)
    return _call(p.knowledge.ingest, episode_id, p.service)


# ------------------------------------------------------------ implicit brain
@router.get("/predictor")
def predictor_info(request: Request):
    """Versions with status (candidate/active/rejected/retired), eval and promoted_at; active_version."""
    return P(request).predictor.info()


@router.post("/predictor/train")
def predictor_train(request: Request):
    """Train a candidate and gate it: adds {version, status, reason, metrics} to the old fields."""
    p = P(request)
    return p.predictor.train(p.service)


@router.get("/predictor/rank/{episode_id}")
def predictor_rank(episode_id: str, request: Request):
    p = P(request)
    ranking = p.predictor.rank(_call(p.service.state, episode_id))
    return {"ranking": ranking, "version": next((r["version"] for r in ranking if r.get("version")), None)}


@router.get("/datasets/summary")
def datasets_summary(request: Request):
    svc = P(request).service
    return {"sft": len(D.sft_records(svc)), "dpo": len(D.dpo_records(svc)), "agl_tasks": len(D.agl_tasks(svc))}


class ExportIn(BaseModel):
    kind: str                     # sft | dpo | agl | parquet
    include_confidential: bool = False


@router.post("/datasets/export")
def datasets_export(body: ExportIn, request: Request):
    p = P(request)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = p.settings.exports_dir
    if body.kind == "sft":
        path = D.write_jsonl(D.sft_records(p.service, body.include_confidential), out / f"sft-{stamp}.jsonl")
    elif body.kind == "dpo":
        path = D.write_jsonl(D.dpo_records(p.service, body.include_confidential), out / f"dpo-{stamp}.jsonl")
    elif body.kind == "agl":
        path = D.write_jsonl(D.agl_tasks(p.service), out / f"agl-tasks-{stamp}.jsonl")
    elif body.kind == "parquet":
        written = D.export_parquet(p.db, out / f"parquet-{stamp}")
        return {"kind": "parquet", "path": str(out / f"parquet-{stamp}"), "tables": written}
    else:
        raise HTTPException(400, "kind must be sft, dpo, agl or parquet")
    lines = sum(1 for _ in open(path, encoding="utf-8"))
    return {"kind": body.kind, "path": str(path), "name": path.name, "records": lines}


@router.get("/datasets/download/{name}")
def datasets_download(name: str, request: Request):
    path = (P(request).settings.exports_dir / name).resolve()
    if path.parent != P(request).settings.exports_dir.resolve() or not path.is_file():
        raise HTTPException(404, "no such export")
    return FileResponse(path, filename=name)


@router.get("/datasets/exports")
def datasets_list(request: Request):
    d = P(request).settings.exports_dir
    return {"exports": sorted(({"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                               for f in d.glob("*.jsonl")), key=lambda e: -e["mtime"])}


# -------------------------------------------------------------- jobs (RL)
class ExploreIn(BaseModel):
    preset: str = "FinFET_4T_SH"
    cells: list[str] = Field(default_factory=lambda: ["INV_X1", "INV_X2", "NAND2_X1", "NOR2_X1", "BUF_X1"])
    episodes: int = Field(5, ge=1, le=500)
    epsilon: float = 0.5
    seed: int = 0


@router.post("/explore", status_code=201)
def start_explore(body: ExploreIn, request: Request):
    p = P(request)
    job = p.jobs.start("explore", body.episodes, lambda job, stop: X.explore(
        p, job, stop, cells=body.cells, preset=body.preset, episodes=body.episodes,
        epsilon=body.epsilon, seed=body.seed))
    return job.view()


class EvalIn(BaseModel):
    variant: str = "scripted"
    max_steps: int = 10


@router.get("/eval/testset")
def eval_testset(request: Request):
    return {"tasks": X.test_set(P(request).settings.data_dir / "eval_set.json"), "variants": X.VARIANTS}


@router.post("/eval", status_code=201)
def start_eval(body: EvalIn, request: Request):
    p = P(request)
    if body.variant not in X.VARIANTS:
        raise HTTPException(400, f"variant must be one of {list(X.VARIANTS)}")
    tasks = X.test_set(p.settings.data_dir / "eval_set.json")
    job = p.jobs.start(f"eval:{body.variant}", len(tasks), lambda job, stop: X.evaluate(
        p, job, stop, variant=body.variant, tasks=tasks, max_steps=body.max_steps))
    return job.view()


@router.get("/eval/history")
def eval_history(request: Request):
    return {"runs": X.eval_history(P(request).db)}


class SweepIn(BaseModel):
    preset: str = "FinFET_4T_SH"
    cell: str = "NAND2_X1"
    netlist_id: str | None = None
    time_limit: int = 60
    # Each variant is a set of knobs applied before re-routing the same placement.
    variants: list[dict] = Field(default_factory=lambda: [
        {"via_cost": 3}, {"via_cost": 6}, {"metal_cost": 2}, {"limit_m2_usage": False}])


@router.post("/sweeps", status_code=201)
def start_sweep(body: SweepIn, request: Request):
    """Experiment zone: fix one placement, re-route it under several parameter sets."""
    p = P(request)
    svc = p.service
    cfg = {"preset": body.preset, "cell": body.cell, "netlist_id": body.netlist_id, "time_limit": body.time_limit}
    ep = _call(svc.create_episode, task=f"routing sweep on a fixed placement of {body.cell}",
               operator="human", config=cfg, tags=["sweep"])

    def run(job, stop):
        job.episodes.append(ep["id"])
        svc.execute(ep["id"], "solve_full", {}, "human", note="sweep: reference placement")
        job.done = 1
        weights_keys = {"metal_cost", "via_cost", "virtual_edge_cost"}
        base = svc.state(ep["id"])
        anchor = base["last_result"]
        rows = []
        for variant in body.variants:
            if stop():
                break
            # Only the weights this variant names; the others go back to the
            # architecture's own cost model (FinFET via 5, CFET via 5/20, QFET 1/3/5).
            svc.execute(ep["id"], "set_objective_weights",
                        {k: variant.get(k) for k in weights_keys} | {"reset_others": True}, "human")
            for k, v in variant.items():
                if k not in weights_keys:
                    svc.execute(ep["id"], "set_solver_option", {"key": k, "value": v}, "human")
            # Re-route the reference placement (route_with_placement pins the
            # latest solution; go back to the anchor by pinning explicitly).
            out = svc.execute(ep["id"], "route_with_placement", {}, "human", note=f"sweep variant {variant}")
            r = out["result"]
            rows.append({"variant": variant, "status": r["status"], "objective": r["objective"],
                         "via_count": r["metrics"].get("via_count"), "wirelength": r["metrics"].get("wirelength"),
                         "walltime": r["walltime"], "verifier": r["verifier"]["pass"], "event_id": out["event_id"]})
            job.done += 1
            job.summary = {"episode": ep["id"], "anchor_objective": anchor and anchor["objective"], "rows": rows}
        svc.close(ep["id"], "success" if rows else "abandoned", "routing sweep", "human")

    job = p.jobs.start("sweep", len(body.variants) + 1, run)
    return {**job.view(), "episode_id": ep["id"]}


@router.get("/jobs")
def jobs(request: Request):
    return {"jobs": [j.view() for j in sorted(P(request).jobs.jobs.values(), key=lambda j: -j.started_at)]}


@router.get("/jobs/{job_id}")
def job(job_id: str, request: Request):
    j = P(request).jobs.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "no such job")
    return j.view()


@router.post("/jobs/{job_id}/stop")
def stop_job(job_id: str, request: Request):
    return {"stopped": P(request).jobs.stop(job_id)}


# --------------------------------------------------------- constraint algebra
class SpecIn(BaseModel):
    spec: dict
    replaces: str | None = None
    overwrite: bool = False


class ProveIn(BaseModel):
    spec_id: str
    builtin_id: str
    preset: str = "FinFET_4T_SH"
    cells: list[str] = Field(default_factory=lambda: ["INV_X1", "NAND2_X1", "NOR2_X1", "AOI21_X1"])
    time_limit: int = 60


def _algebra_call(fn, *a, **kw):
    from cellgen_platform.actions import ActionError
    try:
        return fn(*a, **kw)
    except ActionError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/algebra/blocks")
def algebra_blocks(request: Request):
    return {"blocks": P(request).algebra.list()}


@router.post("/algebra/validate")
def algebra_validate(body: SpecIn, request: Request):
    """Static check only: milliseconds, nothing is saved or solved."""
    return P(request).algebra.analyse(body.spec)


@router.post("/algebra/blocks", status_code=201)
def algebra_compose(body: SpecIn, request: Request):
    p = P(request)
    out = _algebra_call(p.algebra.compose, body.spec, author="human", replaces=body.replaces,
                        overwrite=body.overwrite)
    if out.get("saved"):
        try:
            p.knowledge.bootstrap(p.rules(), p.blocks.list())
        except Exception:
            pass
    return out


@router.get("/algebra/coverage")
def algebra_coverage(request: Request):
    p = P(request)
    return p.algebra.coverage_map([r["id"] for r in p.rules()])


@router.get("/algebra/primitives")
def algebra_primitives(request: Request):
    return {"primitives": P(request).algebra.primitive_demand()}


@router.get("/algebra/proofs")
def algebra_proofs(request: Request):
    return {"proofs": P(request).algebra.proofs()}


@router.post("/algebra/prove", status_code=201)
def algebra_prove(body: ProveIn, request: Request):
    """Equivalence test: default vs built-in disabled vs built-in replaced by the spec, per cell."""
    p = P(request)
    _algebra_call(p.algebra.block, body.spec_id)  # refuse an unknown or invalid spec up front
    if body.builtin_id not in {r["id"] for r in p.rules()}:
        raise HTTPException(422, f"unknown built-in {body.builtin_id!r}")

    def run(job, stop):
        def progress(msg):
            job.log.append(msg)
            job.done = sum(1 for line in job.log if line.endswith(": candidate"))
        out = p.algebra.prove(p.runner, body.spec_id, body.builtin_id, body.preset, body.cells,
                              body.time_limit, stop=stop, progress=progress)
        job.done = len(out["cells"])
        job.summary = out

    job = p.jobs.start("proof", len(body.cells), run)
    return job.view()


# Endpoint packages in cellgen_platform/routes/ (one file each). Paths that
# must sit at the server root (A2A's agent card) go on root_router, which the
# API app mounts next to `router`.
from cellgen_platform.routes import include_all as _include_all  # noqa: E402

root_router = APIRouter(tags=["platform"])
_include_all(router, root_router)
