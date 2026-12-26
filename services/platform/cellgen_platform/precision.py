"""Precision probe (KNS P7, flow F3): replay an entry's named action through the verifier.

Counting how often an action co-occurred with a better verified layout is not
enough: a model follows a stored action whether it is right or wrong, so the
action must be *checked*. A probe takes recorded states from closed train
episodes in which the entry's condition holds, opens a fresh probe episode on
each (operator ``script``, tags ``probe`` and ``probe:<entry>``, the state's
model with a 60 s time cap), applies the named action, solves, and compares
the verified score (or feasibility) with what the state had:

* helpful -- a verified improvement, or a layout where there was none: a success
* harmful -- feasibility lost, the verifier failed, or a worse score
* neutral -- otherwise

An action that starts from a placement (``NEEDS_LAYOUT``) gets the recorded
layout of that state, copied into the probe episode; a state with no layout
before it is not a state the action could have been used in, so it is skipped.

Each trial is a row of ``precision_probes``; ``Knowledge._refresh`` folds the
trials into ``fired`` / ``correct`` / ``precision_lb`` and the gate decides
the entry's status. Probe episodes are never ingested as observations
(``Knowledge.ingest`` skips the ``probe`` tag). Confidential source episodes
are allowed -- probes run locally -- and the probe episode inherits the flag.

    probe(platform, entry_id)      one entry, synchronous
    probe_due(platform, limit=10)  every due entry, synchronous (the flywheel)
    start_job / get_job            background jobs for the HTTP API
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid

from loguru import logger

from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform.db import dumps, loads, now
from cellgen_platform.knowledge import SOLVED, classify, condition_tags
from cellgen_platform.modelconfig import ModelConfig

PROBE_TIME_CAP = 60                 # seconds per probe solve
DUE_AFTER = 24 * 3600               # an entry is probed again after a day
MIN_DUE_SUPPORT = 2                 # ... once it has fired at least this often
SCAN_EPISODES = 400                 # most recent closed train episodes searched for states
COUNTED = ("helpful", "harmful", "neutral")
# action_key keeps only how many transistors these named, not which: not replayable.
COUNT_REDUCED = ("set_hint", "fix_instances", "enable_mirror", "unfix_instances")
NOT_REPLAYABLE = ("finish", "load_cell")
# These read the latest solved placement: a probe has to start from one.
NEEDS_LAYOUT = ("route_with_placement", "resolve_window", "fix_instances")
_NAME = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)")


# ----------------------------------------------------------------- the key
def parse_action_key(key: str) -> list[tuple[str, dict]]:
    """Invert ``knowledge.action_key``: ``'a{"x": 1} + b'`` -> ``[("a", {"x": 1}), ("b", {})]``."""
    dec = json.JSONDecoder()
    steps: list[tuple[str, dict]] = []
    i, n = 0, len(key or "")
    while i < n:
        m = _NAME.match(key, i)
        if not m:
            raise ValueError(f"no action name at {i} in {key!r}")
        name, i = m.group(1), m.end()
        params: dict = {}
        if i < n and key[i] == "{":
            params, i = dec.raw_decode(key, i)
        steps.append((name, params))
        if key.startswith(" + ", i):
            i += 3
        elif key[i:].strip():
            raise ValueError(f"unexpected text at {i} in {key!r}")
        else:
            break
    if not steps:
        raise ValueError("empty action key")
    return steps


def probeable(action: str | None) -> tuple[bool, str, list[tuple[str, dict]]]:
    """Can this entry's action be replayed? ``(ok, reason in plain Chinese, steps)``."""
    if not action:
        return False, "這是文字心得，沒有指名動作，無法重播", []
    try:
        steps = parse_action_key(action)
    except ValueError:
        return False, "看不懂這個動作的寫法，無法重播", []
    for name, params in steps:
        adef = A.REGISTRY.get(name)
        if adef is None:
            return False, f"動作 {name} 已不存在", []
        if adef.readonly or name in NOT_REPLAYABLE:
            return False, f"動作 {name} 不能重播", []
        try:
            adef.params(**params)
        except Exception:
            if name in COUNT_REDUCED:
                return False, f"{name} 只記下動了幾顆電晶體、沒記下是哪幾顆，無法重播", []
            return False, f"{name} 的參數不完整，無法重播", []
    solving = [name for name, _ in steps if A.REGISTRY[name].solves]
    if solving and solving[-1] == "solve_placement_only":
        return False, "只排了位置、還沒接線，單看這一步分不出好壞", []
    return True, "", steps


def needs_layout(steps: list[tuple[str, dict]]) -> bool:
    """Do these steps read a placement before any of them solves for one?"""
    for name, _ in steps:
        if name in NEEDS_LAYOUT:
            return True
        if A.REGISTRY[name].solves:
            return False
    return False


def probe_operator() -> str:
    """``script`` once the service knows that operator, else ``auto_explore`` (also local)."""
    from cellgen_platform import service as S
    return "script" if "script" in S.OPERATORS else "auto_explore"


# ------------------------------------------------------------------ states
def _states_of(platform, eid: str, cache: dict) -> list[dict]:
    """The state after each recorded solve, tagged exactly as ``Knowledge._observe`` tags it."""
    svc = platform.service
    ep = platform.db.one("SELECT initial_config FROM episodes WHERE id=?", (eid,))
    cfg = loads(ep["initial_config"], {}) if ep else {}
    out = []
    for ev in svc.events(eid):
        res = ev.get("result")
        adef = A.REGISTRY.get(ev["action"] or "")
        if ev["kind"] == "action" and adef and adef.solves and res and res.get("status") not in ("ERROR", "QUERY"):
            after = ev["config_after"] or cfg
            k = (after.get("netlist_id"), after.get("preset"), after.get("cell"))
            if k not in cache:
                cache[k] = svc._netlist_stats(after)
            named = F.featurize(after, {**res, "layout_metrics": res.get("metrics")}, cache[k])[1]
            out.append({"episode_id": eid, "seq": ev["seq"], "config": after, "tags": condition_tags(named),
                        "result": res})
        if ev.get("config_after"):
            cfg = ev["config_after"]
    return out


def _changes_config(steps: list[tuple[str, dict]], cfg: dict) -> bool | None:
    """Would the steps change this model? None when that needs a solution or a library to tell."""
    try:
        start = cur = ModelConfig(**cfg)
        for name, params in steps:
            adef = A.REGISTRY[name]
            if adef.solves:
                return True
            cur = adef.apply(cur, adef.params(**params), A.Context())
        return cur.model_dump() != start.model_dump()
    except Exception:
        return None


def candidate_states(platform, entry: dict, max_states: int = 6,
                     steps: list[tuple[str, dict]] | None = None) -> list[dict]:
    """Recorded states of closed train episodes in which the entry's condition holds.

    Skipped: test-split, probe and replay episodes; the state right before an
    observation already counted for this entry (it would count twice); states
    already probed for it; states the action would not change; for an action that
    starts from a placement, states with no layout yet. At most one state per
    episode, spread over cells first."""
    db = platform.db
    conds = set(loads(entry["conditions"], []) or [])
    steps = steps if steps is not None else probeable(entry["action"])[2]
    counted = {(ev.get("episode"), ev.get("seq")) for ev in loads(entry["evidence"], []) or []
               if isinstance(ev, dict) and ev.get("source", "solve") == "solve"}
    probed = {(r["episode_id"], r["state_seq"]) for r in db.query(
        "SELECT episode_id, state_seq FROM precision_probes WHERE entry_id=? AND outcome != 'error'",
        (entry["id"],))}                                # a probe that broke tested nothing: try it again
    from_layout = needs_layout(steps)
    # Probes and replays are left out before the limit: after one busy night they were the
    # newest 396 episodes, filled the window, and every rule found nothing to be tried on.
    eps = db.query("SELECT id, confidential FROM episodes WHERE status != 'open' AND split='train'"
                   " AND NOT EXISTS (SELECT 1 FROM json_each(COALESCE(NULLIF(episodes.tags, ''), '[]'))"
                   " WHERE value IN ('probe', 'replay')) ORDER BY created_at DESC LIMIT ?", (SCAN_EPISODES,))
    cache: dict = {}
    found: list[dict] = []
    for ep in eps:
        states = _states_of(platform, ep["id"], cache)
        for i, s in enumerate(states):
            if not conds <= set(s["tags"]) or (ep["id"], s["seq"]) in probed:
                continue
            nxt = states[i + 1]["seq"] if i + 1 < len(states) else None
            if nxt is not None and (ep["id"], nxt) in counted:
                continue
            if _changes_config(steps, s["config"]) is False:
                continue
            seed = platform.service.layout_at(ep["id"], s["seq"]) if from_layout else None
            if from_layout and seed is None:
                continue
            found.append({**s, "confidential": bool(ep["confidential"]), "seed": seed})
            break
        if len(found) >= 4 * max_states:
            break
    picked, seen = [], set()
    for s in found:                                     # one per (process, cell) first
        key = (s["config"].get("preset"), s["config"].get("cell"))
        if key not in seen:
            seen.add(key)
            picked.append(s)
    picked += [s for s in found if s not in picked]
    return picked[:max_states]


# ------------------------------------------------------------------- probe
def judge(recorded: dict, probe: dict | None) -> str:
    """classify-like verdict of the probe's solve against the recorded state."""
    probe = probe or {}
    if (recorded.get("verifier") or {}).get("pass") is False and (probe.get("verifier") or {}).get("pass"):
        # An unrouted placement or a relaxed rule scores lower than any real layout:
        # the first layout that passes is the improvement, whatever the two scores say.
        return "helpful"
    was, now_solved = recorded.get("status") in SOLVED, probe.get("status") in SOLVED
    if (recorded.get("delta") or {}).get("unrouted") and not now_solved:
        return "neutral"                                # no layout before, none now
    delta: dict = {"baseline": False, "feasible": now_solved}
    if was:
        delta["feasibility_lost"] = not now_solved
        if now_solved and recorded.get("objective") is not None and probe.get("objective") is not None:
            delta["objective"] = round(probe["objective"] - recorded["objective"], 4)
        rv = (recorded.get("metrics") or {}).get("via_count")
        pv = (probe.get("metrics") or {}).get("via_count")
        if now_solved and rv is not None and pv is not None:
            delta["via_count"] = pv - rv
    else:
        delta["feasibility_gained"] = now_solved
    return classify(delta, probe.get("verifier") or {})


def _probe_state(platform, entry_id: str, steps: list[tuple[str, dict]], s: dict) -> dict:
    from cellgen_platform.service import ServiceError
    svc, op = platform.service, probe_operator()
    rec = s["result"]
    cfg = dict(s["config"])
    cfg["time_cap"] = PROBE_TIME_CAP
    cfg["time_limit"] = min(int(cfg.get("time_limit") or PROBE_TIME_CAP), PROBE_TIME_CAP)
    note = f"precision probe {entry_id}"
    pe, last, outcome, detail = None, None, None, {}
    try:
        pe = svc.create_episode(task=f"precision probe {entry_id} on {s['episode_id']} step {s['seq']}",
                                operator=op, config=cfg, split="train", confidential=s["confidential"],
                                parent_id=s["episode_id"], tags=["probe", f"probe:{entry_id}"])["id"]
        if s.get("seed"):
            svc.seed_layout(pe, s["seed"], op)
        before = svc.state(pe)["config"]
        for name, params in steps:
            out = svc.execute(pe, name, params, op, note=note)
            if out.get("result"):
                last = out["result"]
        if not A.REGISTRY[steps[-1][0]].solves:
            if svc.state(pe)["config"] == before:
                outcome = "noop"
            else:
                last = svc.execute(pe, "solve_full", {}, op, note=note)["result"]
    except ServiceError as exc:
        outcome, detail = "error", {"error": str(exc)[:300]}
    except Exception as exc:  # a crash is a failed probe, never a failed job
        logger.exception(f"probe {entry_id} on {s['episode_id']}#{s['seq']} crashed")
        outcome, detail = "error", {"error": f"{type(exc).__name__}: {exc}"[:300]}
    if outcome is None:
        outcome = judge(rec, last)
    if pe is not None:
        try:
            if svc.episode(pe)["status"] == "open":
                ok = bool(last and (last.get("verifier") or {}).get("pass"))
                if outcome in COUNTED and last is not None:
                    svc.execute(pe, "finish", {"outcome": "success" if ok else "abandoned",
                                               "summary": f"probe {entry_id}: {outcome}"}, op)
                else:
                    svc.close(pe, "abandoned", f"probe {entry_id}: {outcome}", op)
        except Exception:
            logger.exception(f"could not close probe episode {pe}")
    row = {"entry_id": entry_id, "episode_id": s["episode_id"], "state_seq": s["seq"], "probe_episode": pe,
           "outcome": outcome, "score_before": rec.get("objective"),
           "score_after": (last or {}).get("objective"), "status_before": rec.get("status"),
           "status_after": (last or {}).get("status"), "detail": dumps(detail), "run_at": now()}
    platform.db.execute(f"INSERT INTO precision_probes ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
    return {**row, "detail": detail}


def probe(platform, entry_id: str, max_states: int = 6) -> dict:
    """Replay one entry's named action on up to ``max_states`` recorded states; update its precision."""
    k, db = platform.knowledge, platform.db
    entry = db.one("SELECT * FROM playbook WHERE id=?", (entry_id,))
    if entry is None:
        raise KeyError(f"no playbook entry {entry_id}")
    ok, reason, steps = probeable(entry["action"])
    if not ok:
        db.execute("UPDATE playbook SET probed_at=? WHERE id=?", (now(), entry_id))
        return {"entry_id": entry_id, "probeable": False, "reason": reason, "trials": 0, "results": []}
    states = candidate_states(platform, entry, max_states, steps)
    results = [_probe_state(platform, entry_id, steps, s) for s in states]
    db.execute("UPDATE playbook SET probed_at=? WHERE id=?", (now(), entry_id))
    was = bool(entry.get("verified"))
    r = k._refresh(entry_id, reason="probe") or entry
    trials = [x for x in results if x["outcome"] in COUNTED]
    if trials and bool(r["verified"]) == was:   # a flip was recorded by _refresh already
        k._record_promotion(r, "kept" if r["verified"] else "rejected", f"probe ({len(trials)} trials)")
    return {"entry_id": entry_id, "probeable": True, "states": len(states), "trials": len(trials),
            "correct": sum(1 for x in trials if x["outcome"] == "helpful"),
            "outcomes": {o: sum(1 for x in results if x["outcome"] == o) for o in {x["outcome"] for x in results}},
            "fired": r["fired"], "precision_lb": r["precision_lb"], "verified": bool(r["verified"]),
            "status": r["status"], "results": results}


def due_entries(platform, limit: int = 10) -> list[dict]:
    """Action entries worth probing now: fired >= 2 (or a curator entry never probed),
    not probed in the last 24 h, and replayable. Entries the gate could promote come first."""
    cutoff = now() - DUE_AFTER
    rows = platform.db.query("SELECT * FROM playbook WHERE action IS NOT NULL AND status != 'retired'"
                             " AND (probed_at IS NULL OR probed_at < ?)", (cutoff,))
    due = [r for r in rows if ((r.get("fired") or 0) >= MIN_DUE_SUPPORT
                               or (r["source"] == "curator" and r.get("probed_at") is None))
           and probeable(r["action"])[0]]
    due.sort(key=lambda r: (r["helpful"] <= r["harmful"], -(r.get("fired") or 0), r["id"]))
    return due[:max(0, int(limit))]


def probe_due(platform, limit: int = 10, max_states: int = 6) -> dict:
    """Probe every due entry (at most ``limit``), synchronously; a summary for the flywheel."""
    entries = due_entries(platform, limit)
    out, errors = [], []
    with _RUN_LOCK:
        for e in entries:
            try:
                res = probe(platform, e["id"], max_states)
                out.append({k: v for k, v in res.items() if k != "results"})
            except Exception as exc:
                logger.exception(f"precision probe of {e['id']} failed")
                errors.append({"entry_id": e["id"], "error": str(exc)[:300]})
    return {"due": len(entries), "probed": len(out), "trials": sum(r.get("trials", 0) for r in out),
            "verified": [r["entry_id"] for r in out if r.get("verified")], "entries": out, "errors": errors}


# ------------------------------------------------------------------- views
def entry_precision(platform, entry_id: str, limit: int = 200) -> dict:
    r = platform.db.one("SELECT * FROM playbook WHERE id=?", (entry_id,))
    if r is None:
        raise KeyError(f"no playbook entry {entry_id}")
    ok, reason, _ = probeable(r["action"])
    probes = platform.db.query("SELECT * FROM precision_probes WHERE entry_id=? ORDER BY id DESC LIMIT ?",
                               (entry_id, int(limit)))
    for p in probes:
        p["detail"] = loads(p["detail"], {})
    k = platform.knowledge
    return {"entry_id": entry_id, "action": r["action"], "status": r["status"], "fired": r["fired"],
            "correct": r["correct"], "precision": round(r["correct"] / r["fired"], 3) if r["fired"] else None,
            "precision_lb": round(float(r["precision_lb"] or 0), 3), "verified": k._is_verified(r),
            "probeable": ok, "reason": reason, "data_class": r["data_class"], "probed_at": r["probed_at"],
            "gate": k.gate_info(), "probes": probes}


def overview(platform) -> dict:
    """Every action entry's precision at a glance, plus what is due."""
    k = platform.knowledge
    rows = platform.db.query("SELECT * FROM playbook WHERE action IS NOT NULL ORDER BY precision_lb DESC, fired DESC")
    entries = [{"id": r["id"], "action": r["action"], "condition": r["condition"], "status": r["status"],
                "fired": r["fired"], "correct": r["correct"], "precision_lb": round(float(r["precision_lb"] or 0), 3),
                "verified": k._is_verified(r), "probeable": probeable(r["action"])[0],
                "data_class": r["data_class"], "probed_at": r["probed_at"]} for r in rows]
    return {"gate": k.gate_info(), "entries": entries, "due": [r["id"] for r in due_entries(platform, 10**6)],
            "jobs": list_jobs()[:20]}


# -------------------------------------------------------------------- jobs
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()
_RUN_LOCK = threading.RLock()       # one probe run at a time: two would replay the same states


def start_job(platform, entry_id: str | None = None, max_states: int = 6) -> dict:
    """Run ``probe`` (one entry) or ``probe_due`` (every due entry) in a background thread."""
    if entry_id and platform.db.one("SELECT id FROM playbook WHERE id=?", (entry_id,)) is None:
        raise KeyError(f"no playbook entry {entry_id}")
    jid = f"pp_{uuid.uuid4().hex[:8]}"
    job = {"job_id": jid, "entry_id": entry_id, "max_states": max_states, "status": "queued",
           "started_at": time.time(), "finished_at": None, "result": None, "error": ""}
    with _JOBS_LOCK:
        _JOBS[jid] = job

    def body():
        try:
            with _RUN_LOCK:
                job["status"] = "running"
                if entry_id:
                    res = probe(platform, entry_id, max_states)
                    job["result"] = {**{k: v for k, v in res.items() if k != "results"},
                                     "results": [{k: v for k, v in x.items() if k != "detail"}
                                                 for x in res.get("results", [])]}
                else:
                    job["result"] = probe_due(platform, max_states=max_states)
            job["status"] = "done"
        except Exception as exc:
            logger.exception(f"precision job {jid} failed")
            job["status"], job["error"] = "error", str(exc)[:500]
        finally:
            job["finished_at"] = time.time()

    threading.Thread(target=body, daemon=True, name=jid).start()
    return dict(job)


def get_job(job_id: str) -> dict | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def list_jobs() -> list[dict]:
    with _JOBS_LOCK:
        return sorted((dict(j) for j in _JOBS.values()), key=lambda j: -j["started_at"])
