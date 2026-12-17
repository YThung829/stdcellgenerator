"""MCP server: the Action API as MCP tools, for Claude Code, opencode or any MCP client.

This is how the cloud teacher (or any external agent) operates the platform.
It speaks HTTP to the running API instead of opening the database itself, so
there is still exactly one writer and one door. The operator identity is
fixed per server instance (``CELLGEN_MCP_OPERATOR``, default ``cloud_model``),
which is what lets the API refuse confidential designs to cloud models.

Register with Claude Code::

    claude mcp add cellgen-platform -- <repo>/.venv/Scripts/python -m cellgen_platform.mcp_server
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

API = os.environ.get("CELLGEN_API_URL", "http://localhost:8000").rstrip("/") + "/api/platform"
OPERATOR = os.environ.get("CELLGEN_MCP_OPERATOR", "cloud_model")

mcp = FastMCP("cellgen-platform", instructions=(
    "CP-SAT standard-cell place & route platform. Open an episode, then act on it with `act`. "
    "Every call is recorded as training data. Read `list_actions` once to learn the verbs and their "
    "parameter schemas. Lower objective is better; the verifier decides success. Call act(..., 'finish') "
    "when done."))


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


@mcp.tool()
def list_actions() -> str:
    """All actions with their parameter JSON schemas, versions and whether they solve."""
    meta = _req("GET", "/meta")
    if "error" in meta:
        return json.dumps(meta)
    return json.dumps([{k: a[k] for k in ("name", "description", "readonly", "solves", "schema")}
                       for a in meta["actions"]], ensure_ascii=False)


@mcp.tool()
def list_cells(preset: str = "FinFET_4T_SH") -> str:
    """Cells available in a preset's netlist, with transistor and net counts."""
    return json.dumps(_req("GET", "/cells", params={"preset": preset}), ensure_ascii=False)


@mcp.tool()
def open_episode(cell: str, task: str, preset: str = "FinFET_4T_SH", time_limit: int = 60) -> str:
    """Start a new episode on a cell. Returns the episode id to pass to `act`."""
    ep = _req("POST", "/episodes", json={"task": task, "operator": OPERATOR,
                                         "config": {"cell": cell, "preset": preset, "time_limit": time_limit}})
    return json.dumps({k: ep.get(k) for k in ("id", "status", "initial_config", "error", "detail")},
                      ensure_ascii=False)


@mcp.tool()
def act(episode_id: str, action: str, params: dict | None = None, reasoning: str = "") -> str:
    """Execute one action on an episode. `reasoning` is stored with the step (why you chose it)."""
    out = _req("POST", f"/episodes/{episode_id}/actions",
               json={"action": action, "params": params or {}, "operator": OPERATOR, "note": reasoning})
    if isinstance(out, dict) and out.get("result"):
        r = out["result"]
        out = {"action": out["action"], "status": r["status"], "objective": r["objective"],
               "delta": r["delta"], "verifier_pass": r["verifier"]["pass"], "metrics": r["metrics"],
               "error": r.get("error") or None}
    return json.dumps(out, ensure_ascii=False, default=str)[:20000]


@mcp.tool()
def episode_state(episode_id: str) -> str:
    """Text summary, current model config, best result, and the brains' advice for this state."""
    brief = _req("GET", f"/agent/brief/{episode_id}")
    ep = _req("GET", f"/episodes/{episode_id}")
    if isinstance(ep, dict) and "state" in ep:
        st = ep["state"]
        return json.dumps({"brief": brief, "config": st["config"], "best_result": st["best_result"],
                           "status": ep["status"]}, ensure_ascii=False, default=str)
    return json.dumps(ep)


@mcp.tool()
def search_knowledge(query: str, episode_id: str | None = None) -> str:
    """Search rules, playbook strategies, wiki pages and similar past cases."""
    params = {"q": query}
    if episode_id:
        params["episode_id"] = episode_id
    return json.dumps(_req("GET", "/knowledge/search", params=params), ensure_ascii=False)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
