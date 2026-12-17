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
    out = []
    for r in _episodes(service, include_confidential):
        ep = service.episode(r["id"], full=True)
        if ep["status"] != "success" or ep["operator"] not in operators:
            continue
        messages = ep["messages"]
        if not messages:
            messages = _synthesize_dialogue(ep)
        out.append({"id": ep["id"], "operator": ep["operator"], "tools": tools,
                    "messages": [_clean(m) for m in messages]})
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

    out_dir.mkdir(parents=True, exist_ok=True)
    written = {}
    for table in ("episodes", "events", "results", "features", "messages", "playbook", "cases"):
        rows = db.query(f"SELECT * FROM {table}")
        if not rows:
            continue
        cols = {k: [r[k] for r in rows] for k in rows[0]}
        pq.write_table(pa.table(cols), out_dir / f"{table}.parquet")
        written[table] = len(rows)
    return written
