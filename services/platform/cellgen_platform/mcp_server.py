"""MCP server: the Action API as MCP tools, for Claude Code, opencode or any MCP client.

This is how the cloud teacher (or any external agent) operates the platform.
It speaks HTTP to the running API instead of opening the database itself, so
there is still exactly one writer and one door.

Operator identity (``CELLGEN_MCP_OPERATOR``) is fixed per server instance:

* ``cloud_model`` (default, the safe choice): the API refuses confidential
  designs, and this server also refuses to read out confidential episodes
  (state, files, knowledge evidence) -- nothing confidential leaves through it.
* ``local_model``: only for an MCP client driven by a model on this machine
  (e.g. opencode on Ollama). Anything else falls back to ``cloud_model``.

Register with Claude Code::

    claude mcp add cellgen-platform -- <repo>/.venv/Scripts/python -m cellgen_platform.mcp_server
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

import httpx

try:                                    # mcp >= 2: FastMCP was renamed MCPServer
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:                     # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

BASE = os.environ.get("CELLGEN_API_URL", "http://localhost:8000").rstrip("/")
API = BASE + "/api/platform"
ALLOWED_OPERATORS = ("cloud_model", "local_model")


def _operator() -> str:
    op = os.environ.get("CELLGEN_MCP_OPERATOR", "cloud_model").strip() or "cloud_model"
    if op not in ALLOWED_OPERATORS:
        print(f"CELLGEN_MCP_OPERATOR={op!r} is not one of {ALLOWED_OPERATORS}; using cloud_model",
              file=sys.stderr)
        op = "cloud_model"
    return op


OPERATOR = _operator()
REFUSED = {"error": 403, "detail": "這是機密設計，雲端模型不能存取（confidential: not available through a cloud MCP server）"}

mcp = _Server("cellgen-platform", instructions=(
    "CP-SAT standard-cell place & route platform. For a quick result call layout_cell(cell, preset). "
    "To work step by step: open_episode, then act on it with `act`; read `list_actions` once to learn the "
    "verbs and their parameter schemas. Every call is recorded as training data. Lower objective is better; "
    "the verifier (solver, structure, logical LVS) decides success. Call act(..., 'finish') when done."))


def _req(method: str, path: str, **kw) -> Any:
    r = httpx.request(method, API + path, timeout=3600, **kw)
    if r.status_code >= 400:
        return {"error": r.status_code, "detail": _detail(r)}
    ct = r.headers.get("content-type", "")
    return r.json() if "json" in ct else r.text


def _detail(r):
    try:
        return r.json().get("detail")
    except Exception:
        return r.text[:500]


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _cloud() -> bool:
    return OPERATOR == "cloud_model"


def _blocked(episode_id: str) -> dict | None:
    """For a cloud server: the refusal if the episode is confidential (or the API error), else None."""
    if not _cloud():
        return None
    ep = _req("GET", f"/episodes/{episode_id}")
    if not isinstance(ep, dict) or "error" in ep:
        return ep if isinstance(ep, dict) else {"error": 500, "detail": str(ep)[:300]}
    return REFUSED if ep.get("confidential") else None


def _secret_ids() -> set[str]:
    eps = _req("GET", "/episodes", params={"limit": 100000})
    if not isinstance(eps, dict):
        return set()
    return {e["id"] for e in eps.get("episodes", []) if e.get("confidential")}


def _scrub(obj):
    if not _cloud():
        return obj
    from cellgen_platform.protocols.common import scrub
    return scrub(obj, _secret_ids())


@mcp.tool()
def list_actions() -> str:
    """All actions with their parameter JSON schemas, versions and whether they solve."""
    meta = _req("GET", "/meta")
    if "error" in meta:
        return _dump(meta)
    return _dump([{k: a[k] for k in ("name", "description", "readonly", "solves", "schema")}
                  for a in meta["actions"]])


@mcp.tool()
def list_cells(preset: str = "FinFET_4T_SH") -> str:
    """Cells available in a preset's netlist, with transistor and net counts."""
    return _dump(_req("GET", "/cells", params={"preset": preset}))


@mcp.tool()
def open_episode(cell: str, task: str, preset: str = "FinFET_4T_SH", time_limit: int = 60) -> str:
    """Start a new episode on a cell. Returns the episode id to pass to `act`."""
    ep = _req("POST", "/episodes", json={"task": task, "operator": OPERATOR,
                                         "config": {"cell": cell, "preset": preset, "time_limit": time_limit}})
    return _dump({k: ep.get(k) for k in ("id", "status", "initial_config", "error", "detail")})


def _short(out):
    if isinstance(out, dict) and out.get("result"):
        r = out["result"]
        return {"action": out["action"], "status": r["status"], "objective": r["objective"],
                "delta": r["delta"], "verifier_pass": r["verifier"]["pass"], "metrics": r["metrics"],
                "error": r.get("error") or None}
    return out


@mcp.tool()
def act(episode_id: str, action: str, params: dict | None = None, reasoning: str = "") -> str:
    """Execute one action on an episode. `reasoning` is stored with the step (why you chose it)."""
    out = _req("POST", f"/episodes/{episode_id}/actions",
               json={"action": action, "params": params or {}, "operator": OPERATOR, "note": reasoning})
    return _dump(_short(out))[:20000]


@mcp.tool()
def episode_state(episode_id: str) -> str:
    """Text summary, current model config, best result, and the brains' advice for this state."""
    refused = _blocked(episode_id)
    if refused:
        return _dump(refused)
    brief = _req("GET", f"/agent/brief/{episode_id}")
    ep = _req("GET", f"/episodes/{episode_id}")
    if isinstance(ep, dict) and "state" in ep:
        st = ep["state"]
        return _dump({"brief": brief, "config": st["config"], "best_result": st["best_result"],
                      "status": ep["status"]})
    return _dump(ep)


@mcp.tool()
def search_knowledge(query: str, episode_id: str | None = None) -> str:
    """Search rules, playbook strategies, wiki pages and similar past cases."""
    params = {"q": query}
    if episode_id:
        refused = _blocked(episode_id)
        if refused:
            return _dump(refused)
        params["episode_id"] = episode_id
    return _dump(_scrub(_req("GET", "/knowledge/search", params=params)))


@mcp.tool()
def flywheel_status() -> str:
    """The data flywheel: every flow's counts, last run, pending work and gate decisions."""
    out = _req("GET", "/flywheel/status")
    if isinstance(out, dict) and out.get("error") == 404:
        out = {"note": "flywheel not loaded on this server", "stats": _req("GET", "/stats")}
    return _dump(_scrub(out))[:20000]


def _files(episode_id: str) -> list | dict:
    out = _req("GET", f"/episodes/{episode_id}/files")
    if not isinstance(out, dict) or "error" in out:
        return out
    files = out.get("files", [])
    for f in files:
        f["url"] = BASE + f["url"]
        if _cloud():
            f.pop("path", None)
    return files


@mcp.tool()
def result_files(episode_id: str) -> str:
    """Download URLs (and, for a local server, paths on disk) of the episode's best layout files."""
    refused = _blocked(episode_id)
    if refused:
        return _dump(refused)
    return _dump({"episode_id": episode_id, "files": _files(episode_id)})


def _summary(episode_id: str) -> dict:
    ep = _req("GET", f"/episodes/{episode_id}")
    if not isinstance(ep, dict) or "state" not in ep:
        return {"episode_id": episode_id, "error": ep}
    st = ep["state"]
    best = st.get("best_result") or st.get("last_result") or {}
    checks = (best.get("verifier") or {}).get("checks") or {}
    return {"episode_id": episode_id, "status": ep["status"], "verified": bool((best.get("verifier") or {}).get("pass")),
            "objective": (st.get("best_result") or {}).get("objective"),
            "checks": {k: (checks.get(k) or {}).get("pass") for k in ("solver", "structure", "lvs")},
            "metrics": best.get("metrics"), "files": _files(episode_id)}


@mcp.tool()
def layout_cell(cell: str, preset: str = "FinFET_4T_SH", mode: str = "solve", time_limit: int = 60,
                max_steps: int = 12) -> str:
    """One call: open an episode, lay the cell out, close it, return checks, objective and file URLs.

    mode "solve": one solve_full (fast, no LLM). mode "agent": the platform's local agent works it
    (up to max_steps turns) -- slower, usually better.
    """
    if mode not in ("solve", "agent"):
        return _dump({"error": 400, "detail": "mode must be 'solve' or 'agent'"})
    ep = _req("POST", "/episodes", json={"task": f"MCP layout_cell {cell} ({mode})", "operator": OPERATOR,
                                         "config": {"cell": cell, "preset": preset, "time_limit": time_limit},
                                         "tags": ["mcp"]})
    if "error" in ep:
        return _dump(ep)
    eid = ep["id"]
    if mode == "solve":
        out = _req("POST", f"/episodes/{eid}/actions",
                   json={"action": "solve_full", "params": {}, "operator": OPERATOR, "note": "layout_cell"})
        if "error" in out:
            return _dump({"episode_id": eid, **out})
        ok = bool(out["result"]["verifier"]["pass"])
        _req("POST", f"/episodes/{eid}/actions",
             json={"action": "finish", "operator": OPERATOR,
                   "params": {"outcome": "success" if ok else "abandoned", "summary": "MCP layout_cell"}})
    else:
        run = _req("POST", "/agent/runs", json={"episode_id": eid, "max_steps": max_steps})
        if "error" in run:
            return _dump({"episode_id": eid, **run})
        deadline = time.time() + max(600, 60 * max_steps + time_limit * max_steps)
        while time.time() < deadline:
            run = _req("GET", f"/agent/runs/{run['id']}")
            if not isinstance(run, dict) or run.get("status") != "running":
                break
            time.sleep(2)
    return _dump(_summary(eid))[:20000]


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
