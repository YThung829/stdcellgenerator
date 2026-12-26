"""Exports that turn the episode database into training data.

* **SFT**  (rejection-sampling fine-tuning): episodes whose outcome the
  verifier confirmed, from teacher operators (human, cloud_model) and -- once
  it is good -- the local model itself. One JSON line per episode, OpenAI chat
  format with ``tools`` and ``tool_calls``; TRL's SFTTrainer, LLaMA-Factory
  (sharegpt/openai format) and Unsloth read it directly.
* **DPO**  preference pairs: (a) a human override of an agent proposal is an
  explicit (rejected, chosen) pair; (b) two steps from the same state where one
  helped and one hurt are an implicit pair.
* **AGL tasks**: the task list Agent Lightning's trainer iterates over (each
  item becomes a rollout's ``input``).
* **Parquet**: the raw layers for DuckDB analysis.

Confidential episodes are excluded unless explicitly included.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from cellgen_platform import actions as A
from cellgen_platform.agent import SYSTEM_PROMPT
from cellgen_platform.db import loads
from cellgen_platform.knowledge import classify

TEACHERS = ("human", "cloud_model", "local_model")


def _episodes(service, include_confidential: bool, splits=("train",)) -> list[dict]:
    rows = service.db.query("SELECT id, confidential, split, tags FROM episodes WHERE status != 'open'")
    return [r for r in rows if (include_confidential or not r["confidential"])
            and r["split"] in splits and "replay" not in (r["tags"] or "")]


def sft_records(service, include_confidential: bool = False, operators=TEACHERS) -> list[dict]:
    tools = A.tool_schemas()
    bad = set() if include_confidential else forbidden_episode_ids(service)
    out = []
    for r in _episodes(service, include_confidential):
        ep = service.episode(r["id"], full=True)
        if ep["status"] != "success" or ep["operator"] not in operators:
            continue
        if any(e["action"] == "finish" and e["params"].get("outcome") == "abandoned" for e in ep["events"]):
            continue            # verified, but its last word was "abandoned": not a habit to teach
        messages = ep["messages"]
        if not messages:
            messages = _synthesize_dialogue(ep)
        # Briefings quote similar cases by id: nothing about a confidential or held-out one leaves.
        clean = [_scrub_message(_clean(m), bad) for m in messages]
        out.append({"id": ep["id"], "operator": ep["operator"], "tools": tools, "messages": clean})
    return out


def _synthesize_dialogue(ep: dict) -> list[dict]:
    """A human or MCP episode has actions but no chat: render one, so it is SFT data too."""
    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": ep["task"] or f"Improve the layout of {ep['initial_config'].get('cell')}"}]
    for i, ev in enumerate(e for e in ep["events"] if e["kind"] in ("action", "query")):
        call_id = f"call_{i}"
        msgs.append({"role": "assistant", "content": ev.get("note") or "",
                     "tool_calls": [{"id": call_id, "type": "function", "function": {
                         "name": ev["action"], "arguments": json.dumps(ev["params"], ensure_ascii=False)}}]})
        res = ev.get("result") or {}
        msgs.append({"role": "tool", "tool_call_id": call_id, "name": ev["action"],
                     "content": json.dumps({k: res.get(k) for k in ("status", "objective", "delta")}
                                           if res else {"ok": True}, ensure_ascii=False)})
    return msgs


def _clean(m: dict) -> dict:
    out = {"role": m["role"], "content": m.get("content") or ""}
    if m.get("tool_calls"):
        out["tool_calls"] = m["tool_calls"]
    if m.get("tool_call_id"):
        out["tool_call_id"] = m["tool_call_id"]
    if m.get("name") and m["role"] == "tool":
        out["name"] = m["name"]
    return out


# ------------------------------------------------------------------ SFT, per turn
# The weight tier's training set (docs/flywheel-design.md F7), after the KNS
# recipe (D:\kns-core\experiments\ft_data.py): each record is the context
# (system + tools + every message before the turn) and ONE target assistant
# turn; the trainer puts the loss on that turn only. Label precision decides
# whether fine-tuning helps, so a turn is a target only when the verifier
# backs it:
#
#   action    an action whose solve produced a verified layout that was not
#             harmful (knowledge.classify: helpful, neutral or the baseline);
#             a configuration action takes the verdict of the solve after it
#   finish    the finish call of a verified-success episode
#   query     a first-time read-only query inside a verified-success episode
#   recovery  a target right after a rejected or failed action: the context
#             holds the mistake and its error, the target is the next good
#             action (KNS: without these the tuned model repeats a rejected move)
#
# Never exported: the test split (and any split but train), confidential
# episodes, episodes tagged probe or replay, harmful or rejected turns.

SFT_SPLITS = ("train",)
_SKIP_TAGS = ("probe", "replay")


def _tags(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(t) for t in raw]
    try:
        val = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return [str(raw)]
    return [str(t) for t in val] if isinstance(val, list) else [str(val)]


def sft_candidates(service, operators=TEACHERS) -> tuple[list[str], dict]:
    """Episode ids the SFT export may read, and how many were left out and why."""
    skipped: dict[str, int] = {}
    keep = []
    for r in service.db.query("SELECT id, status, operator, confidential, split, tags FROM episodes ORDER BY created_at"):
        reason = None
        if r["status"] == "open":
            reason = "open"
        elif r["confidential"]:
            reason = "confidential"
        elif r["split"] not in SFT_SPLITS:
            reason = f"split:{r['split']}"
        elif any(s in t for t in _tags(r["tags"]) for s in _SKIP_TAGS):
            reason = "probe_or_replay"
        elif r["operator"] not in operators:
            reason = f"operator:{r['operator']}"
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
        else:
            keep.append(r["id"])
    return keep, skipped


def _outcome(ev: dict | None, tool_text: str = "") -> dict:
    """What one tool call did: rejected | query | config | solve | finish (+ verdict)."""
    if ev is None:
        # No event: the call never reached the action path (bad JSON, invalid params).
        err = tool_text.lstrip().startswith('{"error"')
        return {"kind": "rejected" if err else "none", "good": False, "failed": err}
    if ev["kind"] == "rejected":
        return {"kind": "rejected", "good": False, "failed": True, "action": ev["action"]}
    if ev["kind"] == "query":
        return {"kind": "query", "good": True, "failed": False, "action": ev["action"],
                "key": (ev["action"], json.dumps(ev["params"], sort_keys=True))}
    if ev["action"] == "finish":
        return {"kind": "finish", "good": None, "failed": False, "action": "finish",
                "outcome": ev["params"].get("outcome")}
    res = ev.get("result")
    if not res or res.get("status") == "QUERY":
        return {"kind": "config", "good": None, "failed": False, "action": ev["action"], "seq": ev["seq"]}
    verdict = classify(res.get("delta") or {}, res.get("verifier") or {})
    verified = bool((res.get("verifier") or {}).get("pass"))
    good = verified and verdict != "harmful"
    return {"kind": "solve", "good": good, "failed": not good, "action": ev["action"], "verdict": verdict,
            "verified": verified, "seq": ev["seq"]}


def _next_solve(events: list[dict], seq: int) -> dict | None:
    for ev in events:
        if ev["seq"] > seq and ev["kind"] == "action" and ev.get("result") and ev["result"].get("status") != "QUERY":
            return _outcome(ev)
    return None


def _label_turn(outcomes: list[dict], events: list[dict], verified_success: bool, seen_queries: set) -> dict:
    """good: a target; failed: the next target is a recovery example."""
    if not outcomes:
        return {"good": False, "failed": False, "kind": None, "verdict": None}
    good, failed, kinds, verdicts = True, False, [], []
    for o in outcomes:
        k = o["kind"]
        if k in ("rejected", "none"):
            good, failed = False, failed or o["failed"]
            continue
        if k == "config":
            nxt = _next_solve(events, o["seq"])
            ok = bool(nxt and nxt["good"])
            good &= ok
            failed |= bool(nxt and nxt["verdict"] == "harmful")
            verdicts.append(nxt["verdict"] if nxt else None)
        elif k == "solve":
            good &= o["good"]
            failed |= o["failed"]
            verdicts.append(o["verdict"])
        elif k == "finish":
            good &= verified_success and o.get("outcome") == "success"
        elif k == "query":
            good &= verified_success and o["key"] not in seen_queries
            seen_queries.add(o["key"])
        kinds.append(k)
    kind = "finish" if "finish" in kinds else ("action" if any(k in ("solve", "config") for k in kinds)
                                               else "query")
    return {"good": good, "failed": failed, "kind": kind, "verdict": next((v for v in verdicts if v), None)}


def _verified_success(ep: dict) -> bool:
    best = (ep.get("state") or {}).get("best_result")
    return ep["status"] == "success" and bool(best and (best.get("verifier") or {}).get("pass"))


def _live_turns(ep: dict) -> list[tuple[list[dict], dict, list[dict]]]:
    """(context, assistant message, outcome per tool call) from the stored dialogue.

    A tool call is matched to the event its execution appended: the event's
    timestamp lies between the assistant message and the call's tool message, and
    it names the same action (a call refused before the action path has no event,
    and clock ticks are coarse enough for the next call's event to share its time).
    """
    msgs = [_clean(m) | {"_ts": m["ts"]} for m in ep["messages"]]
    acts = [e for e in ep["events"] if e["kind"] in ("action", "query", "rejected")]
    out = []
    for i, m in enumerate(msgs):
        if m["role"] != "assistant" or not m.get("tool_calls"):
            continue
        lo = m["_ts"]
        outcomes = []
        by_id = {}
        for t in msgs[i + 1:]:
            if t["role"] != "tool":
                break
            by_id[t.get("tool_call_id")] = t
        for c in m["tool_calls"]:
            t = by_id.get(c.get("id"))
            hi = t["_ts"] if t else lo
            name = (c.get("function") or {}).get("name")
            ev = next((e for e in acts if lo <= e["ts"] <= hi and e["action"] == name), None)
            if ev is not None:
                acts.remove(ev)
            outcomes.append(_outcome(ev, (t or {}).get("content", "")))
            lo = hi
        context = [{k: v for k, v in x.items() if k != "_ts"} for x in msgs[:i]]
        out.append((context, {k: v for k, v in m.items() if k != "_ts"}, outcomes))
    return out


def _tool_payload(ev: dict, summary: str | None) -> str:
    """The tool message LocalAgent would have sent back for this event (agent._compact)."""
    res = ev.get("result")
    if ev["kind"] == "rejected":
        payload = {"error": (ev.get("note") or "rejected")[:800]}
    elif ev["kind"] == "query":
        payload = {"action": ev["action"], "response": (res or {}).get("metrics") or {}}
    elif res:
        payload = {"action": ev["action"], "status": res["status"], "objective": res.get("objective"),
                   "solver_objective": (res.get("metrics") or {}).get("solver_objective"),
                   "delta": res.get("delta"), "verifier_pass": (res.get("verifier") or {}).get("pass"),
                   "error": None}
        if summary:
            payload["state"] = summary
    else:
        payload = {"action": ev["action"], "ok": True}
    return json.dumps(payload, ensure_ascii=False, default=str)[:6000]


def _synth_turns(service, ep: dict) -> list[tuple[list[dict], dict, list[dict]]]:
    """Turns for an episode with actions but no chat (MCP, UI, scripts), in LocalAgent's format."""
    summaries = {r["event_id"]: r["summary"] for r in service.db.query(
        "SELECT event_id, summary FROM features WHERE episode_id=?", (ep["id"],))}
    cfg = ep["initial_config"]
    try:
        from cellgen_platform import features as F
        situation = F.summarize(cfg, None, service._netlist_stats(cfg))
    except Exception:
        situation = f"Cell {cfg.get('cell')} on {cfg.get('preset')}\nNot solved yet."
    task = ep["task"] or f"Produce a clean, verified layout for {cfg.get('cell')} with the lowest objective you can reach."
    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}\n\nCurrent situation:\n{situation}"}]
    out = []
    for i, ev in enumerate(e for e in ep["events"] if e["kind"] in ("action", "query", "rejected")):
        cid = f"call_{i}"
        call = {"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {
            "name": ev["action"], "arguments": json.dumps(ev["params"], ensure_ascii=False)}}]}
        out.append((list(msgs), call, [_outcome(ev)]))
        msgs.append(call)
        msgs.append({"role": "tool", "tool_call_id": cid, "name": ev["action"] or "",
                     "content": _tool_payload(ev, summaries.get(ev["id"]))})
    return out


_EP_ID = re.compile(r"ep_[0-9a-f]{6,}")


def forbidden_episode_ids(service) -> set[str]:
    """Episodes whose ids (and so whatever is said about them) may not appear in an export:
    confidential ones and every split but train (invariants 2 and 7)."""
    rows = service.db.query("SELECT id FROM episodes WHERE confidential=1 OR split NOT IN (%s)"
                            % ",".join("?" * len(SFT_SPLITS)), SFT_SPLITS)
    return {r["id"] for r in rows}


def _scrub_text(text: str, bad: set[str]) -> str:
    """Drop every line that mentions a forbidden episode (a briefing's "Similar case ep_..." line)."""
    if not text or not (set(_EP_ID.findall(text)) & bad):
        return text
    return "\n".join(ln for ln in text.split("\n") if not (set(_EP_ID.findall(ln)) & bad))


def _scrub_value(value, bad: set[str]):
    if isinstance(value, str):
        return _scrub_text(value, bad)
    if isinstance(value, list):
        return [_scrub_value(v, bad) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_value(v, bad) for k, v in value.items()}
    return value


def _scrub_message(m: dict, bad: set[str]) -> dict:
    content = m.get("content") or ""
    if not (set(_EP_ID.findall(content)) & bad):
        return m
    try:                                    # a tool result: scrub inside the JSON strings, keep it valid JSON
        new = json.dumps(_scrub_value(json.loads(content), bad), ensure_ascii=False, default=str)
    except (json.JSONDecodeError, TypeError):
        new = _scrub_text(content, bad)
    return {**m, "content": new}


def _scrub_cell(value, bad: set[str]):
    """One table cell for the parquet dump: drop what names a forbidden episode, mask what is left."""
    if not isinstance(value, str) or not (set(_EP_ID.findall(value)) & bad):
        return value
    text = _scrub_message({"content": value}, bad)["content"]
    return _EP_ID.sub(lambda m: "ep_redacted" if m.group(0) in bad else m.group(0), text)


def mentions(record: dict, bad: set[str]) -> set[str]:
    return set(_EP_ID.findall(json.dumps(record.get("messages"), ensure_ascii=False))) & bad


def sft_turn_records(service, include_recovery: bool = True, operators=TEACHERS,
                     include_synth: bool = True) -> tuple[list[dict], dict]:
    """Per-turn SFT records (see the block comment above) and the export's statistics.

    Context messages that mention a confidential or non-train episode (briefings
    quote similar cases by id) lose those lines; a record that still mentions
    one afterwards (e.g. in its target) is dropped.
    """
    tools = A.tool_schemas()
    ids, skipped = sft_candidates(service, operators)
    bad = forbidden_episode_ids(service)
    records, used = [], []
    stats = {"by_kind": {}, "by_action": {}, "by_source": {}, "turns_seen": 0, "turns_harmful_or_rejected": 0,
             "recovery_dropped": 0, "episodes_without_targets": 0, "messages_redacted": 0,
             "records_dropped_mentions": 0}
    for eid in ids:
        ep = service.episode(eid, full=True)
        source = "live" if ep["messages"] else "synth"
        if source == "synth" and not include_synth:
            skipped["no_dialogue"] = skipped.get("no_dialogue", 0) + 1
            continue
        turns = _live_turns(ep) if source == "live" else _synth_turns(service, ep)
        ok_ep = _verified_success(ep)
        after_failure, seen_q, n_before = False, set(), len(records)
        for idx, (context, msg, outcomes) in enumerate(turns):
            stats["turns_seen"] += 1
            lab = _label_turn(outcomes, ep["events"], ok_ep, seen_q)
            if lab["good"]:
                kind = "recovery" if after_failure else lab["kind"]
                if kind == "recovery" and not include_recovery:
                    stats["recovery_dropped"] += 1
                else:
                    target = {"role": "assistant", "content": msg.get("content") or "",
                              "tool_calls": msg["tool_calls"]}
                    names = [c["function"]["name"] for c in msg["tool_calls"]]
                    clean = [_scrub_message(m, bad) for m in context]
                    stats["messages_redacted"] += sum(a is not b for a, b in zip(clean, context))
                    rec = {"id": f"{eid}#{idx}", "episode_id": eid, "operator": ep["operator"],
                           "source": source, "kind": kind, "actions": names, "verdict": lab["verdict"],
                           "tools": tools, "messages": clean + [target]}
                    if mentions(rec, bad):
                        stats["records_dropped_mentions"] += 1
                    else:
                        records.append(rec)
                        for key, val in (("by_kind", kind), ("by_source", source), *(("by_action", n) for n in names)):
                            stats[key][val] = stats[key].get(val, 0) + 1
            elif outcomes and not lab["good"] and (lab["failed"] or any(o["kind"] == "rejected" for o in outcomes)):
                stats["turns_harmful_or_rejected"] += 1
            if outcomes:
                after_failure = lab["failed"] or (after_failure and not lab["good"])
        if len(records) > n_before:
            used.append(eid)
        else:
            stats["episodes_without_targets"] += 1
    stats.update(episodes_considered=len(ids), episodes_used=len(used), skipped=skipped, episode_ids=used)
    return records, stats


def export_sft(service, out_root: Path, name: str | None = None, include_recovery: bool = True,
               operators=TEACHERS, include_synth: bool = True) -> dict:
    """Write ``<out_root>/<name>/data.jsonl`` and ``manifest.json``; return the manifest."""
    import hashlib
    import re
    import time

    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name or time.strftime("sft-%Y%m%d-%H%M%S")).strip("-") or "sft"
    records, stats = sft_turn_records(service, include_recovery=include_recovery, operators=operators,
                                      include_synth=include_synth)
    out = Path(out_root) / name
    path = write_jsonl(records, out / "data.jsonl")
    eids = sorted(stats.pop("episode_ids"))
    manifest = {
        "name": name, "path": str(path), "records": len(records),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "counts": {k: stats[k] for k in ("by_kind", "by_source", "by_action")},
        "episodes": {"considered": stats["episodes_considered"], "used": stats["episodes_used"],
                     "without_targets": stats["episodes_without_targets"], "skipped": stats["skipped"]},
        "turns": {"seen": stats["turns_seen"], "harmful_or_rejected": stats["turns_harmful_or_rejected"],
                  "recovery_dropped": stats["recovery_dropped"]},
        "scrubbed": {"messages_redacted": stats["messages_redacted"],
                     "records_dropped": stats["records_dropped_mentions"],
                     "rule": "lines naming a confidential or non-train episode id are removed"},
        "filters": {"splits": list(SFT_SPLITS), "confidential": "excluded", "tags_excluded": list(_SKIP_TAGS),
                    "operators": list(operators), "include_recovery": include_recovery,
                    "include_synth": include_synth, "harmful_turns": "excluded",
                    "target": "one assistant turn per record; loss on the last turn only"},
        "episode_ids_sha256": hashlib.sha256("\n".join(eids).encode()).hexdigest(),
        "data_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "tools_sha256": hashlib.sha256(json.dumps(A.tool_schemas(), sort_keys=True).encode()).hexdigest()[:16],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def dpo_records(service, include_confidential: bool = False) -> list[dict]:
    out = []
    for r in _episodes(service, include_confidential):
        ep = service.episode(r["id"], full=True)
        events = ep["events"]
        prompt = [{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": ep["task"] or "Improve the layout."}]
        # (a) explicit: human overrides
        for ev in events:
            if ev["kind"] == "override" and ev["params"].get("chosen"):
                rej, cho = ev["params"]["rejected"], ev["params"]["chosen"]
                out.append({"episode": ep["id"], "kind": "override", "prompt": prompt,
                            "chosen": [_call(cho)], "rejected": [_call(rej)], "note": ev["note"]})
        # (b) implicit: same config fingerprint, one helpful and one harmful step
        by_state: dict[str, dict] = {}
        prev_cfg = json.dumps(ep["initial_config"], sort_keys=True)
        for ev in events:
            if ev["kind"] != "action":
                continue
            res = ev.get("result")
            if res and res["status"] != "QUERY":
                verdict = classify(res.get("delta") or {}, res.get("verifier") or {})
                slot = by_state.setdefault(prev_cfg, {})
                if verdict in ("helpful", "harmful"):
                    slot.setdefault(verdict, ev)
            if ev.get("config_after") and res and res["status"] in ("OPTIMAL", "FEASIBLE"):
                prev_cfg = json.dumps(ev["config_after"], sort_keys=True)
        for slot in by_state.values():
            if "helpful" in slot and "harmful" in slot:
                out.append({"episode": ep["id"], "kind": "outcome_pair", "prompt": prompt,
                            "chosen": [_call(slot["helpful"])], "rejected": [_call(slot["harmful"])]})
    return out


def _call(a: dict) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"id": "c", "type": "function", "function": {
        "name": a["action"], "arguments": json.dumps(a.get("params") or {}, ensure_ascii=False)}}]}


def agl_tasks(service, split: str = "train") -> list[dict]:
    """One task per (cell, preset) that has appeared in an episode of the split."""
    seen = {}
    for r in service.db.query("SELECT id, task, initial_config, confidential, split FROM episodes"):
        if r["confidential"] or r["split"] != split:
            continue
        cfg = loads(r["initial_config"], {})
        key = (cfg.get("preset"), cfg.get("cell"), cfg.get("netlist_id"))
        seen.setdefault(key, {"task": r["task"] or f"Produce a clean, verified layout for {cfg.get('cell')} "
                                                 "with the lowest objective you can reach.",
                              "config": {k: cfg.get(k) for k in ("preset", "cell", "netlist_id", "time_limit")},
                              "split": split})
    return list(seen.values())


def write_jsonl(records: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return path


def export_parquet(db, out_dir: Path) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    # Analysis dump: every split, but nothing of or about a confidential episode (invariant 7).
    secret = {r["id"] for r in db.query("SELECT id FROM episodes WHERE confidential=1")}
    out_dir.mkdir(parents=True, exist_ok=True)
    written = {}
    for table in ("episodes", "events", "results", "features", "messages", "playbook", "cases"):
        rows = [{k: _scrub_cell(v, secret) for k, v in r.items()} for r in db.query(f"SELECT * FROM {table}")
                if r.get("id" if table == "episodes" else "episode_id") not in secret
                and r.get("data_class") != "confidential"]
        if not rows:
            continue
        cols = {k: [r[k] for r in rows] for k in rows[0]}
        pq.write_table(pa.table(cols), out_dir / f"{table}.parquet")
        written[table] = len(rows)
    return written
