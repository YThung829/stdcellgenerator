"""The bridge between the two zones and the platform (docs/flywheel-design.md F9, F10).

* **F9 -- experiment zone -> platform.** A finished experiment run becomes a
  platform episode through ``ActionService.record_external``: the same
  verifier, score and delta path as an in-platform solve, then the episode
  closes and the ``on_finish`` hooks (knowledge ingest, flywheel) fire.
  ``import_run`` is idempotent per run id (``bridge_runs``).
* **F10 -- platform -> dev zone.** ``devzone_backlog`` lists the gaps the
  platform found that only new code can close -- rules agents had to relax,
  solver/verifier disagreements, missing algebra primitives, failed algebra
  proofs, cells nobody manages to lay out, high-support AVOID entries -- each
  with a prompt to paste into the opencode sandbox.

Best-known solutions: ``best_known`` takes the minimum verified score per
(preset, cell) over every episode in this platform, imported runs included.
(``experiments/exp1_gate.py`` computes its own BKS from its own per-variant
databases and ``screen.json``; imported runs do not enter those -- they are a
frozen experiment.)
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections import defaultdict
from pathlib import Path

from loguru import logger

from cellgen_platform.db import Database, dumps, loads, now
from cellgen_platform.modelconfig import parse_option_value

SCHEMA = """
CREATE TABLE IF NOT EXISTS bridge_runs (
    run_id        TEXT PRIMARY KEY,
    episode_id    TEXT NOT NULL,
    imported_at   REAL NOT NULL,
    experiment_id TEXT,
    artifact_id   TEXT,
    preset        TEXT,
    cell          TEXT,
    run_status    TEXT
);
CREATE INDEX IF NOT EXISTS bridge_runs_exp ON bridge_runs(experiment_id);
"""

_lock = threading.Lock()

SOLVED = {"OPTIMAL", "FEASIBLE"}
# Engine flags that are ModelConfig fields, not cell-config overrides.
_FIELD_KEYS = {"seed", "max_time.value", "max_time.time", "enable_routing"}


def ensure(db: Database) -> None:
    if getattr(db, "_bridge_ready", False):
        return
    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)
    db._bridge_ready = True


# ------------------------------------------------------------------ F9
def _parse_overrides(raw) -> dict:
    """Experiment overrides (``["via_cost=5", ...]`` or a dict) -> {key: value}."""
    if isinstance(raw, dict):
        return dict(raw)
    out = {}
    for item in raw or []:
        key, sep, value = str(item).partition("=")
        if sep and key.strip():
            out[key.strip()] = parse_option_value(value.strip())
    return out


def run_config(platform, run: dict) -> dict:
    """The ModelConfig fields an experiment run solved with."""
    ov = _parse_overrides(run.get("overrides"))
    cfg: dict = {}
    if "seed" in ov:
        cfg["seed"] = int(ov["seed"])
    tl = ov.get("max_time.time") or run.get("max_time")
    if tl:
        cfg["time_limit"] = int(tl)
    if ov.get("enable_routing") is False:
        cfg["enable_routing"] = False
    cfg["overrides"] = {k: v for k, v in ov.items() if k not in _FIELD_KEYS}
    blocks, disabled = _artifact_blocks(platform, run)
    if blocks:
        cfg["blocks"] = blocks
    if disabled:
        cfg["disabled_builtins"] = disabled
    return cfg


def _artifact_blocks(platform, run: dict) -> tuple[list[dict], list[str]]:
    """Blocks and relaxed built-ins of the run's artifact, so the verifier sees them."""
    from cellgen_platform.blocks import scan_source

    art = run.get("artifact")
    aid = run.get("artifact_id")
    if not art and aid:
        # Not shipped with the record: the block library reads the same store.
        blocks = [{"id": b["id"], "source": b["source"], "path": b["path"], "artifact_id": aid}
                  for b in platform.blocks.list() if b.get("artifact_id") == aid]
        return blocks, []
    if not art:
        return [], []
    manifest = art.get("manifest") or {}
    enabled = {p.get("id"): p for p in manifest.get("plugins", []) or [] if isinstance(p, dict)}
    blocks = []
    for plugin in art.get("plugins", []) or []:
        for info in scan_source(plugin.get("source", "")):
            m = enabled.get(info["id"])
            if m is not None and m.get("enabled") is False:
                continue
            blocks.append({"id": info["id"], "source": plugin["source"], "path": Path(plugin["path"]).name,
                           "artifact_id": aid, "params": (m or {}).get("params") or {}})
    return blocks, sorted(manifest.get("builtins", []) or [])


def _outcome(run: dict) -> dict:
    status = str(run.get("status") or "").upper()
    arts = dict(run.get("artifacts") or {})
    if status in ("", "OK", "DONE"):
        status = "FEASIBLE" if run.get("objective") is not None else "ERROR"
        log = arts.get("log")
        if status == "FEASIBLE" and log and Path(log).is_file():
            # CP-SAT's own verdict is only in the log (as SolverRunner reads it).
            found = re.findall(r"^status:\s*(\w+)", Path(log).read_text(encoding="utf-8", errors="replace"),
                               re.MULTILINE)
            if found and found[-1].upper() in SOLVED:
                status = found[-1].upper()
    elif status == "FAILED":
        status = "ERROR"
    out_dir = run.get("output_dir")
    if out_dir and run.get("cell"):
        d, cell = Path(out_dir), run["cell"]
        for key, rel in (("res", f"result/{cell}.res"), ("var", f"result/{cell}.var"),
                         ("gds", f"gds/{cell}.gds"), ("png", f"view/{cell}.png")):
            if key not in arts and (d / rel).is_file():
                arts[key] = str(d / rel)
    return {"run_id": run.get("id") or run.get("_id"), "status": status, "objective": run.get("objective"),
            "walltime": run.get("walltime"), "metrics": run.get("metrics") or {}, "artifacts": arts,
            "error": run.get("error") or ""}


def import_run(platform, run: dict) -> str:
    """One experiment run -> one closed platform episode. Idempotent per run id."""
    db = platform.db
    ensure(db)
    run_id = str(run.get("id") or run.get("_id") or "")
    if not run_id:
        raise ValueError("run has no id")
    with _lock:
        row = db.one("SELECT episode_id FROM bridge_runs WHERE run_id=?", (run_id,))
        if row:
            return row["episode_id"]
        exp, aid = run.get("experiment_id") or "", run.get("artifact_id")
        tags = ["experiment", f"exp:{exp}"] + ([f"artifact:{aid}"] if aid else [])
        name = run.get("experiment_name") or exp
        eid = platform.service.record_external(
            cell=run["cell"], preset=run["preset"], config=run_config(platform, run), outcome=_outcome(run),
            operator="script", tags=tags, task=f"實驗 {name}：{run['cell']}（run {run_id}）",
            split=run.get("split", "train"), artifact_id=aid)
        db.execute("INSERT OR IGNORE INTO bridge_runs (run_id, episode_id, imported_at, experiment_id, artifact_id,"
                   " preset, cell, run_status) VALUES (?,?,?,?,?,?,?,?)",
                   (run_id, eid, now(), exp, aid, run["preset"], run["cell"], str(run.get("status") or "")))
    logger.info(f"[bridge] run {run_id} -> episode {eid}")
    return eid


def list_runs(platform, limit: int = 200, experiment_id: str | None = None) -> list[dict]:
    ensure(platform.db)
    cond, args = "", []
    if experiment_id:
        cond, args = " WHERE b.experiment_id=?", [experiment_id]
    rows = platform.db.query(
        "SELECT b.*, e.status AS episode_status,"
        " (SELECT r.objective FROM results r WHERE r.episode_id=b.episode_id AND r.status!='QUERY'"
        "  ORDER BY r.event_id DESC LIMIT 1) AS score,"
        " (SELECT json_extract(r.verifier, '$.pass') FROM results r WHERE r.episode_id=b.episode_id"
        "  AND r.status!='QUERY' ORDER BY r.event_id DESC LIMIT 1) AS verified"
        f" FROM bridge_runs b LEFT JOIN episodes e ON e.id=b.episode_id{cond}"
        " ORDER BY b.imported_at DESC LIMIT ?", (*args, int(limit)))
    for r in rows:
        r["verified"] = bool(r["verified"])
    return rows


def best_known(platform) -> list[dict]:
    """Best verified score per (preset, cell) over all episodes, imported runs included."""
    rows = platform.db.query(
        "SELECT json_extract(e.initial_config, '$.preset') AS preset,"
        " json_extract(e.initial_config, '$.cell') AS cell, r.objective AS score, e.id AS episode_id,"
        " e.operator AS operator FROM results r JOIN episodes e ON e.id=r.episode_id"
        " WHERE r.status IN ('OPTIMAL','FEASIBLE') AND r.objective IS NOT NULL"
        " AND json_extract(r.verifier, '$.pass')=1 AND e.confidential=0"
        " AND e.tags NOT LIKE '%\"replay\"%'")
    best: dict[tuple, dict] = {}
    for r in rows:
        k = (r["preset"], r["cell"])
        if k not in best or r["score"] < best[k]["score"]:
            best[k] = {**r, "source": "experiment" if r["operator"] == "script" else "platform"}
    return sorted(best.values(), key=lambda r: (r["preset"] or "", r["cell"] or ""))


# ------------------------------------------------------------------ F10
def _public_episodes(db: Database) -> dict[str, dict]:
    """Non-confidential, non-replay episodes: what the dev-zone backlog may mention.

    The suggestion text is pasted into the opencode sandbox, whose model may
    be a cloud one: confidential designs never appear in it.
    """
    out = {}
    for r in db.query("SELECT id, status, operator, split, tags, initial_config FROM episodes WHERE confidential=0"):
        tags = loads(r["tags"], [])
        if "replay" in tags:
            continue
        cfg = loads(r["initial_config"], {})
        if cfg.get("netlist_id"):
            continue  # an uploaded netlist: treat as customer data
        out[r["id"]] = {**r, "tags": tags, "cfg": cfg}
    return out


def _item(kind, key, title, detail, episodes, count, suggestion) -> dict:
    eps = sorted(set(e for e in episodes if e))
    return {"id": f"{kind}:{key}", "kind": kind, "title": title, "detail": detail,
            "episodes": eps[:20], "count": int(count), "suggestion": suggestion}


def devzone_backlog(platform, avoid_support: int = 3, stuck_min: int = 2) -> list[dict]:
    db = platform.db
    eps = _public_episodes(db)
    items: list[dict] = []

    # 1. Rules agents switched off to get a layout.
    relaxed: dict[str, list[str]] = defaultdict(list)
    for r in db.query("SELECT episode_id, params FROM events WHERE kind='action' AND action='relax_rule'"):
        if r["episode_id"] in eps:
            rule = loads(r["params"], {}).get("rule_id")
            if rule:
                relaxed[rule].append(r["episode_id"])
    for rule, ids in relaxed.items():
        items.append(_item(
            "relax_rule", rule, f"規則 {rule} 常被關掉",
            f"agent 為了排出版面，關掉內建規則 {rule} 共 {len(ids)} 次（{len(set(ids))} 個 episode）。"
            "關掉規則的結果驗證器不算通過。",
            ids, len(ids),
            f"請寫一個 constraint plugin（@constraint）取代內建規則 `{rule}`：保留它真正要擋的情況，"
            "但放寬讓 cell 排不出來的部分。放在 plugins/ 底下，用 smoke 跑 INV_X1 與 NAND2_X1 確認可解，"
            f"再匯出 artifact。之後在平台用 add_block 掛上，或用 compose_block 寫成代數積木並宣告 replaces=\"{rule}\"。"))

    # 2. Layouts the solver accepted and the verifier rejected (model gaps).
    gaps: dict[str, list[dict]] = defaultdict(list)
    for r in db.query("SELECT episode_id, kind, detail FROM model_gaps WHERE resolved=0"):
        if r["episode_id"] in eps:
            gaps[r["kind"]].append(r)
    for kind, rows in gaps.items():
        sample = "；".join(sorted({str(r["detail"])[:120] for r in rows})[:3])
        what = "結構檢查" if kind == "structure" else ("邏輯 LVS" if kind == "lvs" else kind)
        items.append(_item(
            "model_gap", kind, f"求解器放行、{what}不通過",
            f"求解器說合法，但{what}找到 {len(rows)} 個問題。例如：{sample}", [r["episode_id"] for r in rows],
            len(rows),
            f"約束模型少了一條規則：求解器接受的版面在{what}失敗（例：{sample}）。"
            "請寫一個 constraint plugin 把這種情況在模型裡擋掉，smoke 確認原本出錯的 cell 現在通過驗證，再匯出 artifact。"))

    # 3. Algebra primitives agents asked for that do not exist yet.
    for r in db.query("SELECT primitive, COUNT(*) AS n, GROUP_CONCAT(episode_id) AS eps"
                      " FROM primitive_requests GROUP BY primitive"):
        ids = [e for e in (r["eps"] or "").split(",") if e in eps]
        items.append(_item(
            "primitive", r["primitive"], f"缺少代數原語 {r['primitive']}",
            f"agent 組積木時用到還沒實作的原語 {r['primitive']}，共 {r['n']} 次。", ids, r["n"],
            f"請在 engine 的 constraint algebra 實作原語 `{r['primitive']}`（terms 與編譯到 CP-SAT 的規則），"
            "附單元測試，並更新 coverage.json；完成後被它擋住的內建規則就能用代數積木取代。"))

    # 4. Algebra blocks whose equivalence proof failed.
    for r in db.query("SELECT spec_id, builtin_id, preset, verdict, COUNT(*) AS n FROM block_proofs"
                      " WHERE verdict IN ('different','vacuous') GROUP BY spec_id, builtin_id, verdict"):
        why = "和內建規則結果不同" if r["verdict"] == "different" else "沒有任何作用（關掉內建規則也一樣）"
        items.append(_item(
            "compose_failure", f"{r['spec_id']}~{r['builtin_id']}", f"積木 {r['spec_id']} 證明失敗",
            f"代數積木 {r['spec_id']} 想取代 {r['builtin_id']}，在 {r['preset']} 上{why}。", [], r["n"],
            f"代數積木 `{r['spec_id']}` 無法證明等價於內建規則 `{r['builtin_id']}`（{why}）。"
            "請在開發區用 Python plugin 寫出等價的約束，對照內建規則在同一批 cell 上的 objective，"
            "確認相同後匯出 artifact。"))
    compose_rejects: dict[str, list[str]] = defaultdict(list)
    for r in db.query("SELECT episode_id, note FROM events WHERE kind='rejected' AND action='compose_block'"):
        if r["episode_id"] in eps:
            compose_rejects[re.sub(r"\s+", " ", str(r["note"]))[:160]].append(r["episode_id"])
    for note, ids in compose_rejects.items():
        if len(ids) >= 2:
            items.append(_item(
                "compose_failure", f"rejected:{hashlib.sha1(note.encode()).hexdigest()[:8]}", "組積木一再被拒",
                f"compose_block 被拒 {len(ids)} 次：{note}", ids, len(ids),
                f"agent 組代數積木時一再被拒，原因：{note}。請判斷是缺原語還是規格寫法不清楚，"
                "補原語或在開發區寫成 Python plugin。"))

    # 5. Cells nobody lays out: failed / abandoned at least twice, never verified.
    by_cell: dict[tuple, dict] = defaultdict(lambda: {"bad": [], "good": 0})
    for eid, e in eps.items():
        if e["status"] == "open":
            continue
        k = (e["cfg"].get("preset", ""), e["cfg"].get("cell", ""))
        if e["status"] in ("success", "taken_over"):
            by_cell[k]["good"] += 1
        elif e["status"] in ("abandoned", "failed", "unverified"):
            by_cell[k]["bad"].append(eid)
    for (preset, cell), v in sorted(by_cell.items()):
        if v["good"] == 0 and len(v["bad"]) >= stuck_min:
            items.append(_item(
                "stuck_cell", f"{preset}/{cell}", f"{cell} 在 {preset} 一直排不出來",
                f"{cell}（{preset}）失敗或放棄 {len(v['bad'])} 次，從沒通過驗證。", v["bad"], len(v["bad"]),
                f"`{cell}` 在製程 `{preset}` 上一直無法得到通過驗證的版面。請在開發區用 smoke 跑這顆 cell，"
                "從 log 找出是哪條約束讓它無解（可逐一關掉內建規則試），"
                "再寫一個 constraint plugin 或放置提示讓它可解，匯出 artifact 後開一個實驗驗證。"))

    # 6. AVOID entries with high support: a knob that keeps hurting.
    cols = {c["name"] for c in db.query("PRAGMA table_info(playbook)")}
    for r in db.query("SELECT * FROM playbook WHERE status='avoid'"):
        support = int(r.get("fired") or 0) if "fired" in cols and r.get("fired") else \
            int(r["helpful"] or 0) + int(r["harmful"] or 0) + int(r["neutral"] or 0)
        if support < avoid_support:
            continue
        if "data_class" in cols and r.get("data_class") == "confidential":
            continue
        ev = [e for e in ((x.get("episode") if isinstance(x, dict) else x) for x in loads(r["evidence"], []) or [])
              if e in eps]
        items.append(_item(
            "avoid", r["id"], f"一直有害的做法：{r['action'] or r['advice']}",
            f"條目 [{r['id']}]：在「{r['condition']}」時，{r['advice']}（有害 {r['harmful']} 次，"
            f"支持數 {support}）。", ev, support,
            f"平台知識顯示在「{r['condition']}」條件下做 `{r['action'] or r['advice']}` 一再讓結果變差"
            f"（條目 {r['id']}）。請在開發區寫一個 constraint plugin 或 solver 預設，"
            "讓這種情況不再需要這個動作，或讓 agent 一開始就避開。"))

    items.sort(key=lambda i: (-i["count"], i["kind"], i["id"]))
    return items
