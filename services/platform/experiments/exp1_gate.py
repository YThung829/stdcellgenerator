"""Experiment 1: does verifier-gated explicit knowledge make the local model better?

Design: docs/experiments/exp1-verifier-gate.md. Variants:

  v0  local LLM, no knowledge
  v1  local LLM + explicit brain, reflections admitted through the verifier gate (ours)
  v2  local LLM + explicit brain, same reflections, no gate (ACE-style)

Every variant runs on its own copy of a frozen snapshot of the episode database,
so test episodes never feed any variant's knowledge and variants cannot see each
other. Subcommands, in order:

  snapshot   copy data/platform into data/experiments/exp1/base (SQLite backup API)
  screen     default solve + scripted baseline on every candidate test task;
             keep the tasks with headroom -> tasks.json
  build      v0/v1/v2 copies of base; offline reflection for v1 and v2 with one
             shared, prompt-keyed reflector cache
  run        local agent on every (seed, task, variant); resumable
  report     metrics, best-known solutions, paired bootstrap -> docs/experiments/exp1-report.md

Run from services/platform:  PYTHONUTF8=1 ../../.venv/Scripts/python.exe -m experiments.exp1_gate <cmd>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import sqlite3
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path

from cellgen_platform import features as F
from cellgen_platform.agent import LocalAgent, ScriptedPolicy
from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.modelconfig import ModelConfig
from cellgen_platform.platform import Platform
from cellgen_platform.reflection import ID_RE

CITE_RE = re.compile(r"\b((?:pb|in)-\d{4})\b")   # cited with or without brackets

ROOT = REPO_ROOT / "data" / "experiments" / "exp1"
SOURCE = REPO_ROOT / "data" / "platform"
REPORT = REPO_ROOT / "docs" / "experiments" / "exp1-report.md"
VARIANTS = ("v0", "v1", "v2")
TEST_CELLS = ("AND3_X1", "NOR4_X1", "XOR2_X1", "AND4_X1", "XOR2AOI22_X1", "LHQ_X1", "AOI22XOR2_X1")
PRESETS = ("FinFET_4T_SH", "FinFET_3T_SH", "FinFET_2M0_SH", "FinFET_4T_SH_1M2",
           "FinFET_4T_SH_0M2", "QFET_4T_SH", "CFET_4T_SH")
TIME_LIMIT = 60
TIME_CAP = 90          # design §4: no solve may run longer, whatever the agent asks
MAX_STEPS = 10


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def platform_at(path: Path) -> Platform:
    return Platform(replace(Settings(), data_dir=path))


def copy_tree(src: Path, dst: Path) -> None:
    """Copy a data dir: the database through the backup API (safe while the API
    is writing), the small directories as files. Solver artifacts stay where
    they are; results point at them by absolute path."""
    dst.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(src / "episodes.sqlite") as s, sqlite3.connect(dst / "episodes.sqlite") as d:
        s.backup(d)
    for sub in ("wiki", "blocks", "netlists", "models"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, dst / sub, dirs_exist_ok=True)


# ----------------------------------------------------------------- snapshot
def snapshot(_args) -> None:
    if (ROOT / "base").exists():
        sys.exit(f"{ROOT / 'base'} exists; delete it by hand to re-snapshot")
    copy_tree(SOURCE, ROOT / "base")
    db = sqlite3.connect(ROOT / "base" / "episodes.sqlite")
    leak = db.execute("SELECT COUNT(*) FROM episodes WHERE split='train' AND ("
                      + " OR ".join(f"initial_config LIKE '%\"{c}\"%'" for c in TEST_CELLS) + ")").fetchone()[0]
    n = db.execute("SELECT COUNT(*) FROM episodes WHERE split='train' AND status!='open'").fetchone()[0]
    log(f"snapshot: {n} closed train episodes; {leak} train episodes on a test cell")
    if leak:
        sys.exit("a test cell appears in the train split: fix the split before going on")


# ------------------------------------------------------------------- screen
def screen(args) -> None:
    p = platform_at(_fresh(ROOT / "screen"))
    svc = p.service
    rows = []
    for preset in PRESETS:
        for cell in TEST_CELLS:
            task = {"preset": preset, "cell": cell}
            ep = svc.create_episode(task=f"exp1 screen {cell} on {preset}", operator="auto_explore",
                                    config={**task, "time_limit": TIME_LIMIT}, split="test",
                                    tags=["exp1", "exp1:screen"])
            try:
                ScriptedPolicy(max_tries=args.tries, operator="auto_explore").run(svc, ep["id"], None)
            except Exception as exc:
                log(f"{cell} {preset}: {exc}")
                svc.close(ep["id"], "abandoned", str(exc), "auto_explore")
            full = svc.episode(ep["id"], full=True)
            solves = [e["result"] for e in full["events"] if e.get("result") and e["result"]["status"] != "QUERY"]
            first = solves[0] if solves else None
            best = full["state"]["best_result"]
            row = {**task, "episode": ep["id"],
                   "default_pass": bool(first and first["verifier"].get("pass")),
                   "default_score": first and first["objective"],
                   "scripted_pass": bool(best and best["verifier"].get("pass")),
                   "scripted_score": best and best["objective"]}
            row["headroom"] = (not row["default_pass"]) or (
                row["scripted_pass"] and row["default_score"] is not None
                and row["scripted_score"] is not None and row["scripted_score"] < row["default_score"])
            rows.append(row)
            log(json.dumps(row))
    keep = [r for r in rows if r["headroom"]]
    (ROOT / "screen.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    (ROOT / "tasks.json").write_text(json.dumps([{"preset": r["preset"], "cell": r["cell"]} for r in keep],
                                                indent=1), encoding="utf-8")
    log(f"screen: {len(keep)} of {len(rows)} tasks have headroom -> tasks.json")


def _fresh(path: Path) -> Path:
    if path.exists():
        sys.exit(f"{path} exists; delete it by hand to redo this step")
    copy_tree(ROOT / "base", path)
    return path


# -------------------------------------------------------------------- build
class CachedLLM:
    """Prompt-keyed memo so v1 and v2 get the same reflection for the same prompt."""

    def __init__(self, complete, path: Path):
        self.complete, self.path = complete, path
        self.cache = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        self.hits = self.misses = 0

    def __call__(self, prompt: str) -> str:
        key = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.misses += 1
        try:
            out = self.complete(prompt)
        except Exception as exc:          # a runaway generation times out: skip, do not cache
            log(f"reflector call failed: {type(exc).__name__}")
            self.errors = getattr(self, "errors", 0) + 1
            return ""
        self.cache[key] = out
        self.path.write_text(json.dumps(self.cache), encoding="utf-8")
        return out


def build(args) -> None:
    for v in VARIANTS:
        path = _fresh(ROOT / v)
        if v == "v0":
            continue
        p = platform_at(path)
        k = p.knowledge
        k.gated = v == "v1"
        llm = CachedLLM(p.chat_client().complete, ROOT / "reflect_cache.json")
        k.llm = llm
        t0 = time.time()
        out = k.reflect_offline(p.service, epochs=args.epochs)
        live = p.db.query("SELECT status, COUNT(*) n FROM playbook WHERE action IS NULL GROUP BY status")
        log(f"build {v}: {out}; insights {[(r['status'], r['n']) for r in live]}; "
            f"cache hits {llm.hits} misses {llm.misses}; {time.time() - t0:.0f}s")


# ---------------------------------------------------------------------- run
def _first_briefing(p: Platform, task: dict) -> set[str]:
    """What the agent would be told about this task before its first move."""
    cfg = ModelConfig(**task).model_dump()
    vector, named = F.featurize(cfg, None, p.service._netlist_stats(cfg))
    return set(p.knowledge.context_for_agent({"features": named, "vector": vector}).split("\n"))


def run(args) -> None:
    tasks = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    if args.limit:
        tasks = tasks[:args.limit]
    done_path = ROOT / "runs.jsonl"
    done = {(r["seed"], r["preset"], r["cell"], r["variant"])
            for r in map(json.loads, done_path.read_text(encoding="utf-8").splitlines())} \
        if done_path.is_file() else set()
    plats = {v: platform_at(ROOT / v) for v in VARIANTS}
    for v, p in plats.items():
        p.knowledge.llm = None                     # frozen: no reflection during the evaluation
        p.knowledge.gated = v != "v2"
        # Opening a store may re-derive its statuses with the gate on (the gate settings changed
        # since, or a count was healed), which turns v2 into v1. Derive them again for this arm.
        p.knowledge.recompute_precision(record=False)
    differ = sum(_first_briefing(plats["v1"], t) != _first_briefing(plats["v2"], t) for t in tasks)
    log(f"first briefing differs between v1 and v2 in {differ} of {len(tasks)} tasks")
    if tasks and not differ and not getattr(args, "force", False):
        raise SystemExit("v1 and v2 tell the agent the same thing in every task: the comparison would measure "
                         "nothing. Change what the ungated arm shows first (--force runs it anyway).")
    for seed in range(args.seeds):
        for t in tasks:
            order = list(VARIANTS)
            random.Random(f"{seed}{t['preset']}{t['cell']}").shuffle(order)   # no fixed variant order
            for v in order:
                if (seed, t["preset"], t["cell"], v) in done:
                    continue
                p = plats[v]
                svc = p.service
                ep = svc.create_episode(task=f"Reach a verified layout of {t['cell']} with the lowest objective.",
                                        operator="local_model", config={**t, "time_limit": TIME_LIMIT,
                                                                         "time_cap": TIME_CAP},
                                        split="test", tags=["exp1", f"exp1:{v}", f"seed:{seed}"])
                t0 = time.time()
                try:
                    LocalAgent(svc, p.knowledge, p.predictor, p.chat_client(), max_steps=MAX_STEPS,
                               epsilon=0.0, use_explicit=v != "v0", use_implicit=False).run(ep["id"], ep["task"])
                except Exception as exc:
                    log(f"{v} {t}: {exc}")
                    if svc.episode(ep["id"])["status"] == "open":
                        svc.close(ep["id"], "abandoned", str(exc), "local_model")
                rec = {"seed": seed, **t, "variant": v, "episode": ep["id"], "sec": round(time.time() - t0)}
                with done_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                log(json.dumps(rec))


# ------------------------------------------------------------------- report
def _episode_metrics(p: Platform, eid: str) -> dict:
    svc = p.service
    ep = svc.episode(eid, full=True)
    best = ep["state"]["best_result"]
    acts = [e for e in ep["events"] if e["kind"] == "action"]
    solves = [e for e in acts if e.get("result") and e["result"]["status"] != "QUERY"]
    msgs = svc.messages(eid)
    shown = set()
    cited = set()
    # The model works through tool calls with empty reply text, so a citation
    # can sit in the reply, a tool call's arguments, or an action's note/params.
    for m in msgs:
        if m["role"] == "assistant":
            cited.update(CITE_RE.findall(m.get("content") or ""))
            cited.update(CITE_RE.findall(json.dumps(m.get("tool_calls") or [], ensure_ascii=False)))
        else:
            shown.update(ID_RE.findall(m.get("content") or ""))
    for e in acts:
        cited.update(CITE_RE.findall(e.get("note") or ""))
        cited.update(CITE_RE.findall(json.dumps(e.get("params") or {}, ensure_ascii=False)))
    unproven = 0
    for pid in shown & cited:
        r = p.db.one("SELECT helpful, action FROM playbook WHERE id=?", (pid,))
        unproven += bool(r and r["action"] is None and r["helpful"] == 0)
    return {"pass": bool(best and best["verifier"].get("pass")),
            "score": best["objective"] if best and best["verifier"].get("pass") else None,
            "steps": len(acts), "solves": len(solves), "shown": len(shown), "cited": len(shown & cited),
            "cited_unproven": unproven}


def _bootstrap(diffs: list[float], n: int = 10000) -> tuple[float, float, float]:
    rng = random.Random(0)
    means = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(n))
    return statistics.fmean(diffs), means[int(0.025 * n)], means[int(0.975 * n)]


def report(_args) -> None:
    runs = [json.loads(x) for x in (ROOT / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    plats = {v: platform_at(ROOT / v) for v in VARIANTS}
    for r in runs:
        r.update(_episode_metrics(plats[r["variant"]], r["episode"]))
    # Best-known solution per task: every verified score we have, screen included.
    bks: dict[tuple, float] = {}
    screen_rows = json.loads((ROOT / "screen.json").read_text(encoding="utf-8")) if (ROOT / "screen.json").is_file() else []
    for s in screen_rows:
        for ok, sc in ((s["default_pass"], s["default_score"]), (s["scripted_pass"], s["scripted_score"])):
            if ok and sc is not None:
                k = (s["preset"], s["cell"])
                bks[k] = min(bks.get(k, sc), sc)
    for r in runs:
        if r["score"] is not None:
            k = (r["preset"], r["cell"])
            bks[k] = min(bks.get(k, r["score"]), r["score"])
    for r in runs:
        b = bks.get((r["preset"], r["cell"]))
        r["gap"] = (r["score"] / b - 1) if (r["score"] is not None and b) else None
        r["hit"] = r["gap"] is not None and r["gap"] <= 0.01

    def agg(rows):
        n = len(rows)
        gaps = [r["gap"] for r in rows if r["gap"] is not None]
        return {"n": n, "pass": sum(r["pass"] for r in rows) / n if n else 0,
                "hit": sum(r["hit"] for r in rows) / n if n else 0,
                "gap": statistics.fmean(gaps) if gaps else None,
                "solves": statistics.fmean(r["solves"] for r in rows) if n else 0,
                "sec": statistics.fmean(r["sec"] for r in rows) if n else 0,
                "cite": sum(r["cited"] for r in rows) / max(1, sum(r["shown"] for r in rows)),
                "unproven": sum(r["cited_unproven"] for r in rows)}

    # A task no variant (nor the screen) ever solved has no reference and says
    # nothing about the comparison: it stays in the per-task table, not in the main one.
    all_tasks = {(r["preset"], r["cell"]) for r in runs}
    dropped = sorted(t for t in all_tasks if t not in bks)
    scored = [r for r in runs if (r["preset"], r["cell"]) in bks]
    by_v = {v: [r for r in scored if r["variant"] == v] for v in VARIANTS}
    lines = ["# 實驗 1 結果：驗證器把關的顯式知識", "",
             f"產生時間：{time.strftime('%Y-%m-%d %H:%M')}　　設計：`exp1-verifier-gate.md`　　"
             f"episode 數：{len(runs)}　　任務數：{len(all_tasks)}（有參考解 {len(all_tasks) - len(dropped)}）　　"
             f"seed 數：{len({r['seed'] for r in runs})}　　每次求解上限 {TIME_CAP} 秒", "",
             f"主表與配對比較只算有最佳已知解的任務；{len(dropped)} 個任務三組都沒解出、篩選也沒有，"
             "沒有參考可比，只列在最後的每任務表。", "",
             "| 變體 | n | 成功率 | 達標率（BKS 1% 內） | 平均差距（成功者） | 平均求解次數 | 平均秒數 | 引用率 | 引用未驗證條目 |",
             "|---|---|---|---|---|---|---|---|---|"]
    names = {"v0": "V0 無知識", "v1": "V1 把關", "v2": "V2 不把關"}
    for v in VARIANTS:
        a = agg(by_v[v])
        gap = "-" if a["gap"] is None else f"{a['gap']:.1%}"
        lines.append(f"| {names[v]} | {a['n']} | {a['pass']:.0%} | {a['hit']:.0%} | {gap} | "
                     f"{a['solves']:.1f} | {a['sec']:.0f} | {a['cite']:.0%} | {a['unproven']} |")
    lines += ["", "## 配對比較（以任務為單位，達標率差，95% bootstrap 信賴區間）", ""]
    tasks = sorted(t for t in all_tasks if t in bks)

    def task_hit(v, t):
        rows = [r for r in by_v[v] if (r["preset"], r["cell"]) == t]
        return statistics.fmean(r["hit"] for r in rows) if rows else None

    for a, b in (("v1", "v0"), ("v1", "v2"), ("v2", "v0")):
        diffs = [task_hit(a, t) - task_hit(b, t) for t in tasks
                 if task_hit(a, t) is not None and task_hit(b, t) is not None]
        if len(diffs) >= 2:
            m, lo, hi = _bootstrap(diffs)
            lines.append(f"- {names[a]} − {names[b]}：{m:+.1%}（{lo:+.1%} ~ {hi:+.1%}），{len(diffs)} 個任務")
    lines += ["", "## 每個任務", "", "| 製程 | Cell | BKS | V0 | V1 | V2 |", "|---|---|---|---|---|---|"]
    for t in sorted(all_tasks):
        cells = []
        for v in VARIANTS:
            rows = [r for r in runs if r["variant"] == v and (r["preset"], r["cell"]) == t]
            cells.append(" ".join("✓" if r["hit"] else ("○" if r["pass"] else "✗") for r in rows) or "-")
        lines.append(f"| {t[0]} | {t[1]} | {bks.get(t, '-')} | " + " | ".join(cells) + " |")
    lines += ["", "✓ 達標　○ 通過驗證但未達標　✗ 未通過", ""]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "runs-scored.json").write_text(json.dumps(runs, indent=1), encoding="utf-8")
    log(f"report -> {REPORT}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("snapshot")
    s = sub.add_parser("screen")
    s.add_argument("--tries", type=int, default=4)
    b = sub.add_parser("build")
    b.add_argument("--epochs", type=int, default=1)
    r = sub.add_parser("run")
    r.add_argument("--seeds", type=int, default=1)
    r.add_argument("--force", action="store_true", help="run even if v1 and v2 would tell the agent the same")
    r.add_argument("--limit", type=int, default=0)
    sub.add_parser("report")
    args = ap.parse_args()
    {"snapshot": snapshot, "screen": screen, "build": build, "run": run, "report": report}[args.cmd](args)


if __name__ == "__main__":
    main()
