"""Build a whole cell library on one process and let the flywheel turn.

Not a controlled experiment: one system, the real store (data/platform), the
cells in order from easy to hard. Each cell is one train episode worked by the
local agent with everything on (explicit knowledge, the predictor). When it
closes, the platform's own finish hook ingests it: verified solves count on
playbook entries, the reflector tags the insights the agent was shown and adds
new ones. The next cell is briefed from the grown store.

A cell the local agent cannot verify is "stuck": it goes to stuck.json for a
stronger operator (Claude) to work, and later passes retry the stuck cells, so
what the stronger operator taught shows up as cells the local agent now
solves on its own.

    python -m experiments.library_run run --preset FinFET_2M0_SH [--pass 1] [--limit N]
    python -m experiments.library_run status

Writes data/library/<preset>/{runs.jsonl,stuck.json,curve.md}.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("CELLGEN_LLM_REFLECTOR", "1")   # ingest reflects: the flywheel's explicit half

from cellgen_platform.agent import LocalAgent          # noqa: E402
from cellgen_platform.config import REPO_ROOT, Settings  # noqa: E402
from cellgen_platform.platform import Platform         # noqa: E402
from cellgen_platform.reflection import ID_RE          # noqa: E402

CDL = REPO_ROOT / "engine" / "input" / "cdl" / "PROBE_2F4T.cdl"
OUT = REPO_ROOT / "data" / "library"
TIME_LIMIT = 60
MAX_STEPS = 12
RETRAIN_EVERY = 8


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def library_cells(cdl: Path = CDL) -> list[dict]:
    """Every subckt with its transistor count, easiest first."""
    cells, name, n = [], None, 0
    for line in cdl.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.upper().startswith(".SUBCKT"):
            name, n = s.split()[1], 0
        elif s.upper().startswith(".ENDS") and name:
            cells.append({"cell": name, "transistors": n})
            name = None
        elif name and s[:1].upper() == "M":
            n += 1
    # Ties: smaller drive first, then by name, so X1 teaches X2.
    return sorted(cells, key=lambda c: (c["transistors"], c["cell"].rsplit("_X", 1)[-1].zfill(3), c["cell"]))


def _paths(preset: str) -> dict:
    d = OUT / preset
    d.mkdir(parents=True, exist_ok=True)
    return {"dir": d, "runs": d / "runs.jsonl", "stuck": d / "stuck.json", "curve": d / "curve.md"}


def _read_runs(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] \
        if path.is_file() else []


def _store_counts(p: Platform) -> dict:
    rows = p.db.query("SELECT status, action IS NULL AS insight FROM playbook")
    c = Counter((("in" if r["insight"] else "pb") + ":" + r["status"]) for r in rows)
    return dict(sorted(c.items()))


def _episode_record(p: Platform, eid: str) -> dict:
    svc = p.service
    ep = svc.episode(eid, full=True)
    best = ep["state"]["best_result"]
    acts = [e for e in ep["events"] if e["kind"] == "action"]
    solves = [e for e in acts if e.get("result") and e["result"]["status"] != "QUERY"]
    shown, cited = set(), set()
    for m in svc.messages(eid):
        ids = set(re.findall(ID_RE, m.get("content") or ""))
        if m["role"] == "assistant":
            cited |= ids
            cited |= set(re.findall(ID_RE, json.dumps(m.get("tool_calls") or "")))
        else:
            shown |= ids
    for e in acts:
        cited |= set(re.findall(ID_RE, e.get("note") or ""))
    ok = bool(best and best["verifier"].get("pass"))
    first_ok = next((i + 1 for i, e in enumerate(solves)
                     if (e["result"].get("verifier") or {}).get("pass")), None)
    return {"status": ep["status"], "pass": ok, "score": best["objective"] if ok else None,
            "dummies": (best or {}).get("config", {}).get("overrides", {}).get("insert_num_db") if ok else None,
            "steps": len(acts), "solves": len(solves), "solves_to_first_pass": first_ok,
            "shown": sorted(shown), "cited": sorted(shown & cited), "summary": (ep.get("summary") or "")[:300]}


def run(args) -> None:
    paths = _paths(args.preset)
    done = {(r["pass_no"], r["cell"]) for r in _read_runs(paths["runs"])}
    if args.pass_no == 1:
        todo = library_cells()
    else:
        stuck = json.loads(paths["stuck"].read_text(encoding="utf-8")) if paths["stuck"].is_file() else []
        todo = [c for c in library_cells() if c["cell"] in {s["cell"] for s in stuck if not s.get("resolved")}]
    if args.only:
        todo = [c for c in todo if c["cell"] in set(args.only.split(","))]
    if args.limit:
        todo = todo[:args.limit]
    p = Platform(Settings())
    svc = p.service
    log(f"{args.preset} pass {args.pass_no}: {len(todo)} cells; store {_store_counts(p)}")
    since_train = 0
    for i, c in enumerate(todo):
        if (args.pass_no, c["cell"]) in done:
            continue
        ep = svc.create_episode(
            task=f"Reach a verified layout of {c['cell']} on {args.preset} with the lowest objective.",
            operator="local_model", config={"preset": args.preset, "cell": c["cell"], "time_limit": TIME_LIMIT},
            split="train", tags=["library", f"library:{args.preset}", f"library:pass{args.pass_no}"])
        t0 = time.time()
        try:
            LocalAgent(svc, p.knowledge, p.predictor, p.chat_client(), max_steps=MAX_STEPS,
                       use_explicit=True, use_implicit=True).run(ep["id"], ep["task"])
        except Exception as exc:
            log(f"{c['cell']}: agent error {type(exc).__name__}: {exc}")
            if svc.episode(ep["id"])["status"] == "open":
                svc.close_with_best(ep["id"], f"agent error: {exc}"[:300], "local_model")
        rec = {"pass_no": args.pass_no, "index": i + 1, **c, "episode": ep["id"],
               "sec": round(time.time() - t0), **_episode_record(p, ep["id"]), "store": _store_counts(p)}
        with paths["runs"].open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"[{i + 1}/{len(todo)}] {c['cell']} ({c['transistors']}T): "
            f"{'PASS ' + str(rec['score']) if rec['pass'] else 'STUCK'} in {rec['solves']} solves, {rec['sec']}s; "
            f"cited {rec['cited']}; store {rec['store']}")
        _update_stuck(paths, rec)
        since_train += 1
        if since_train >= RETRAIN_EVERY:
            since_train = 0
            try:
                log(f"predictor: {p.predictor.maybe_retrain(min_new=1) or 'no new samples'}")
            except Exception as exc:
                log(f"predictor training skipped: {exc}")
    write_curve(args.preset)


def _update_stuck(paths: dict, rec: dict) -> None:
    stuck = json.loads(paths["stuck"].read_text(encoding="utf-8")) if paths["stuck"].is_file() else []
    by = {s["cell"]: s for s in stuck}
    if rec["pass"]:
        if rec["cell"] in by:
            by[rec["cell"]].update(resolved=True, resolved_by=f"local_model pass {rec['pass_no']}",
                                   resolved_episode=rec["episode"])
    else:
        s = by.setdefault(rec["cell"], {"cell": rec["cell"], "transistors": rec["transistors"], "episodes": []})
        s["episodes"].append(rec["episode"])
        s["last_summary"] = rec["summary"]
        s.setdefault("resolved", False)
    paths["stuck"].write_text(json.dumps(list(by.values()), indent=1, ensure_ascii=False), encoding="utf-8")


def write_curve(preset: str) -> Path:
    """The flywheel, as one table per pass: does it get cheaper and surer as cells go by?"""
    paths = _paths(preset)
    runs = _read_runs(paths["runs"])
    lines = [f"# Library run: {preset}", "",
             f"Updated {time.strftime('%Y-%m-%d %H:%M')}. One row per cell, in the order worked.", ""]
    for pn in sorted({r["pass_no"] for r in runs}):
        rows = [r for r in runs if r["pass_no"] == pn]
        n_ok = sum(r["pass"] for r in rows)
        lines += [f"## Pass {pn}: {n_ok}/{len(rows)} verified", "",
                  "| # | cell | T | result | score | dummies | solves | to first pass | s | cited | store |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['index']} | {r['cell']} | {r['transistors']} | {'✓' if r['pass'] else '✗'} | "
                         f"{r['score'] if r['score'] is not None else '-'} | {r['dummies'] or '-'} | {r['solves']} | "
                         f"{r['solves_to_first_pass'] or '-'} | {r['sec']} | {' '.join(r['cited']) or '-'} | "
                         f"{', '.join(f'{k} {v}' for k, v in r['store'].items())} |")
        thirds = [rows[k * len(rows) // 3:(k + 1) * len(rows) // 3] for k in range(3)]
        lines += ["", "By thirds of the run (later cells are larger, so flat is already learning):", ""]
        for k, part in enumerate(thirds):
            if part:
                ok = [r for r in part if r["pass"]]
                lines.append(f"- third {k + 1}: {len(ok)}/{len(part)} verified, "
                             f"{sum(r['solves'] for r in part) / len(part):.1f} solves/cell, "
                             f"{sum(r['sec'] for r in part) / len(part):.0f} s/cell")
        lines.append("")
    stuck = json.loads(paths["stuck"].read_text(encoding="utf-8")) if paths["stuck"].is_file() else []
    if stuck:
        lines += ["## Stuck cells", ""]
        lines += [f"- {s['cell']} ({s['transistors']}T): "
                  f"{'resolved by ' + s.get('resolved_by', '') if s.get('resolved') else 'open'}"
                  for s in stuck]
    paths["curve"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    return paths["curve"]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="library_run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--preset", default="FinFET_2M0_SH")
    r.add_argument("--pass", dest="pass_no", type=int, default=1, help="1 = every cell; 2+ = open stuck cells")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--only", default="", help="comma-separated cells")
    s = sub.add_parser("status")
    s.add_argument("--preset", default="FinFET_2M0_SH")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        run(a)
    else:
        print(write_curve(a.preset).read_text(encoding="utf-8"))


if __name__ == "__main__":
    sys.exit(main())
