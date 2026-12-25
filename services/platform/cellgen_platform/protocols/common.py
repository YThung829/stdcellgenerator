"""What AG-UI, A2A and MCP share: open an episode, solve it once, describe it.

Every function takes the operator it acts for, and passes it to
``ActionService`` so a cloud operator never sees a confidential episode
(the service refuses with 403).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from cellgen_platform import agent as AG
from cellgen_platform.service import ServiceError

API = "/api/platform"
CHECKS = ("solver", "structure", "lvs")
FILE_MIME = {"png": "image/png", "gds": "application/octet-stream", "lef": "text/plain", "res": "text/plain",
             "var": "text/plain", "log": "text/plain", "json": "application/json", "svg": "image/svg+xml"}


# ------------------------------------------------------------------ episodes
def open_episode(p, *, cell: str | None = None, preset: str | None = None, netlist_id: str | None = None,
                 netlist_text: str | None = None, time_limit: int | None = None, operator: str = "local_model",
                 task: str = "", tags: list[str] | None = None) -> str:
    """Create an episode for a cell on a process (preset), optionally on an uploaded netlist."""
    svc = p.service
    confidential = False
    if netlist_text:
        digest = hashlib.sha256(netlist_text.encode()).hexdigest()
        existing = svc.netlist_meta(f"nl_{digest[:10]}")
        if operator == "cloud_model" and existing.get("confidential"):
            raise ServiceError("這份電路是機密，雲端呼叫者不能使用（confidential netlist）", 403)
        # A netlist a cloud caller sent us is not a secret to the cloud; one
        # from a local operator stays confidential by default.
        meta = existing if existing else svc.save_netlist(netlist_text, confidential=operator != "cloud_model")
        netlist_id = meta["id"]
        cell = cell or (meta.get("cells") or [None])[0]
    if netlist_id:
        confidential = bool(svc.netlist_meta(netlist_id).get("confidential"))
    if not cell:
        raise ServiceError("請指定 cell（missing cell）")
    config = {"cell": cell}
    if preset:
        config["preset"] = preset
    if netlist_id:
        config["netlist_id"] = netlist_id
    if time_limit:
        # The limit the caller asked for holds for every solve; the agent cannot raise it.
        config["time_limit"] = config["time_cap"] = int(time_limit)
    ep = svc.create_episode(task=task or f"layout {cell} on {preset or 'default'}", operator=operator,
                            config=config, confidential=confidential, tags=tags or [])
    return ep["id"]


def solve_once(p, episode_id: str, operator: str, *, finish: bool = True, on_event=None,
               should_stop=lambda: False) -> dict:
    """One solve_full (no LLM), then finish when asked. Emits the same events as the agent."""
    emit = on_event or (lambda kind, data: None)
    svc = p.service
    emit("step_started", {"turn": 1})
    cid = "call_solve_full"
    emit("tool_call", {"id": cid, "name": "solve_full", "args": "{}"})
    try:
        out = svc.execute(episode_id, "solve_full", {}, operator, note="one-shot solve")
        payload = AG._compact(out)
    except ServiceError as exc:
        out, payload = None, {"error": str(exc)}
    emit("tool_result", {"id": cid, "name": "solve_full", "payload": payload, "out": out})
    emit("step_finished", {"turn": 1})
    if finish and not should_stop() and svc.episode(episode_id)["status"] == "open":
        best = svc.state(episode_id)["best_result"]
        ok = bool(best and (best.get("verifier") or {}).get("pass"))
        args = {"outcome": "success" if ok else "abandoned",
                "summary": f"one-shot solve; best objective {best and best.get('objective')}"}
        emit("step_started", {"turn": 2})
        emit("tool_call", {"id": "call_finish", "name": "finish", "args": json.dumps(args)})
        fin = svc.execute(episode_id, "finish", args, operator)
        emit("tool_result", {"id": "call_finish", "name": "finish", "payload": AG._compact(fin), "out": fin})
        emit("step_finished", {"turn": 2})
    return payload


def build_agent(p, *, operator: str | None = None, model: str | None = None, max_steps: int = 12,
                client=None) -> AG.LocalAgent:
    client = client or p.chat_client(model)
    op = operator
    if AG.is_cloud_model(getattr(client, "model", model)):
        op = "cloud_model"          # a cloud model is a cloud operator, whoever asked
    return AG.LocalAgent(p.service, p.knowledge, p.predictor, client, max_steps=max_steps,
                         epsilon=p.settings.explore_epsilon, operator=op,
                         max_nudges=getattr(p.settings, "agent_nudges", None))


# ------------------------------------------------------------------ views
def _best_or_last(st: dict) -> dict | None:
    return st.get("best_result") or st.get("last_result")


def snapshot(p, episode_id: str, operator: str | None = None) -> dict:
    """The state an AG-UI front end shows (and A2A returns as the summary)."""
    svc = p.service
    ep = svc.episode(episode_id, operator=operator)
    st = svc.state(episode_id, operator=operator)
    cfg = st["config"]
    best = st.get("best_result")
    shown = _best_or_last(st)
    ver = (shown or {}).get("verifier") or {}
    checks = {k: ((ver.get("checks") or {}).get(k) or {}).get("pass") for k in CHECKS} if shown else \
        {k: None for k in CHECKS}
    image = None
    if shown and (shown.get("artifacts") or {}).get("png") and Path(shown["artifacts"]["png"]).is_file():
        image = f"{API}/events/{shown['event_id']}/image"
    return {
        "episode_id": episode_id, "cell": cfg.get("cell"), "preset": cfg.get("preset"),
        "netlist_id": cfg.get("netlist_id"), "status": ep["status"], "operator": ep["operator"],
        "confidential": bool(ep["confidential"]),
        "best_objective": (best or {}).get("objective"),
        "last_status": (st.get("last_result") or {}).get("status"),
        "verified": bool(ver.get("pass")) if shown else False,
        "checks": checks,
        "metrics": {k: v for k, v in ((shown or {}).get("metrics") or {}).items()
                    if isinstance(v, (int, float, str, bool)) or v is None},
        "steps": sum(1 for e in svc.events(episode_id) if e["kind"] == "action"),
        "layout_image_url": image,
        "layout_url": f"{API}/events/{shown['event_id']}/layout"
        if shown and shown.get("status") in ("OPTIMAL", "FEASIBLE") else None,
    }


def result_files(p, episode_id: str, operator: str | None = None, with_paths: bool = True) -> list[dict]:
    """The files of the episode's best layout: kind, name, download URL (and path on disk)."""
    svc = p.service
    st = svc.state(episode_id, operator=operator)
    shown = _best_or_last(st)
    if not shown:
        return []
    eid = shown["event_id"]
    out = []
    for kind, path in sorted((shown.get("artifacts") or {}).items()):
        if kind == "run_id" or not isinstance(path, str) or not Path(path).is_file():
            continue
        f = {"kind": kind, "name": Path(path).name, "url": f"{API}/results/{eid}/files/{kind}",
             "mime": FILE_MIME.get(kind, "application/octet-stream"), "bytes": Path(path).stat().st_size}
        if with_paths:
            f["path"] = str(path)
        out.append(f)
    if shown.get("status") in ("OPTIMAL", "FEASIBLE"):
        out.append({"kind": "layout", "name": f"{episode_id}-layout.json", "url": f"{API}/events/{eid}/layout",
                    "mime": "application/json"})
    return out


def artifact_path(p, event_id: int, kind: str) -> Path | None:
    from cellgen_platform.db import loads

    row = p.db.one("SELECT artifacts FROM results WHERE event_id=?", (event_id,))
    path = (loads(row["artifacts"], {}) if row else {}).get(kind)
    if kind == "run_id" or not isinstance(path, str) or not Path(path).is_file():
        return None
    return Path(path)


def json_patch(old, new, path: str = "") -> list[dict]:
    """RFC 6902 operations that turn ``old`` into ``new`` (dicts recurse, the rest is replaced)."""
    if isinstance(old, dict) and isinstance(new, dict):
        ops = []
        for k in old:
            if k not in new:
                ops.append({"op": "remove", "path": f"{path}/{_esc(k)}"})
        for k, v in new.items():
            if k not in old:
                ops.append({"op": "add", "path": f"{path}/{_esc(k)}", "value": v})
            elif old[k] != v:
                ops.extend(json_patch(old[k], v, f"{path}/{_esc(k)}"))
        return ops
    if old == new:
        return []
    return [{"op": "replace", "path": path or "", "value": new}]


def _esc(k) -> str:
    return str(k).replace("~", "~0").replace("/", "~1")


def scrub(obj, secret_ids: set[str]):
    """Drop list items that mention a confidential episode or are marked confidential."""
    if isinstance(obj, dict):
        return {k: scrub(v, secret_ids) for k, v in obj.items()}
    if isinstance(obj, list):
        out = []
        for item in obj:
            if isinstance(item, dict) and item.get("data_class") == "confidential":
                continue
            text = json.dumps(item, default=str)
            if any(sid in text for sid in secret_ids):
                continue
            out.append(scrub(item, secret_ids))
        return out
    return obj


# ------------------------------------------------------------- free text
_CELL = re.compile(r"\b([A-Z][A-Z0-9]*_X\d+[A-Z0-9]*)\b")


def parse_text_request(p, text: str) -> dict:
    """"route NAND2_X1 on FinFET_4T_SH" -> {skill, cell, preset, mode}."""
    out: dict = {}
    low = text.lower()
    presets = sorted(p.presets(), key=len, reverse=True)
    for pr in presets:
        if re.search(rf"(?<![\w]){re.escape(pr.lower())}(?![\w])", low):
            out["preset"] = pr
            break
    m = _CELL.search(text)
    if m:
        out["cell"] = m.group(1)
    elif out.get("preset"):
        try:
            names = [c["cell"] for c in p.cells(out["preset"])]
        except Exception:
            names = []
        for n in sorted(names, key=len, reverse=True):
            if re.search(rf"\b{re.escape(n)}\b", text, re.IGNORECASE):
                out["cell"] = n
                break
    if re.search(r"\b(agent|ai|llm)\b|代理|AI 幫我", text, re.IGNORECASE):
        out["mode"] = "agent"
    if re.search(r"flywheel|飛輪|status|狀態", low) and "cell" not in out:
        out["skill"] = "flywheel-status"
    elif "cell" in out:
        out["skill"] = "layout-cell"
    else:
        out["skill"] = "ask-knowledge"
        out["query"] = text
    return out
