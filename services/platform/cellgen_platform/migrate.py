"""One-off data migrations for the episode database.

    python -m cellgen_platform.migrate relabel-layers [--db PATH] [--dry-run]
    python -m cellgen_platform.migrate recount [--data DIR] [--dry-run]
    python -m cellgen_platform.migrate repair-outcomes [--db PATH] [--dry-run]

relabel-layers: results recorded before layouts carried their process's
layer names labelled wirelength by routing index ("M0" was really PC on
FinFET, "M2" was M1), and QFET placements were dropped by the parser (an
extra Z column), so their width read 0. Re-parse each result from its .res
artifact when the file is still there (else from the stored segments), with
the episode preset's metal layer names, and rewrite layout and metrics.

recount: a solve with no solved layout before it was recorded as a baseline,
so the step that turned an INFEASIBLE cell into a layout (dummies, a looser
weight) never counted for the playbook. Recompute every stored delta with the
current rule, then reset the action entries' counts (ids and text kept) and
re-ingest every closed train episode. Insights and their reflector tags stay.
Also needed after 2026-12-26: a routed layout used to be scored against a placement
without wires, and the placement itself counted as a failed layout. Replays of an
action that cannot be judged on its own any more are marked ``void``.

repair-outcomes: a model that ended with "abandoned" (or was stopped) after a layout had
passed every check was recorded as a failure. Mark those episodes, and the case kept from
them, as the successes they are; what the model said stays in its finish event.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from cellgen_platform.layout import layout_metrics, metal_layers, parse_res

REPO = Path(__file__).resolve().parents[3]


def relabel_layers(db_path: Path, engine_src: Path, dry_run: bool = False) -> dict:
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    names_cache: dict[str, list[str]] = {}
    stats = {"rows": 0, "reparsed": 0, "relabelled": 0, "skipped": 0}
    rows = db.execute(
        "SELECT r.event_id, r.layout, r.artifacts, e.config_after FROM results r"
        " JOIN events e ON e.id = r.event_id WHERE r.layout IS NOT NULL").fetchall()
    for row in rows:
        stats["rows"] += 1
        preset = (json.loads(row["config_after"] or "{}") or {}).get("preset") or ""
        if preset not in names_cache:
            names_cache[preset] = metal_layers(engine_src, preset)
        names = names_cache[preset]
        if not names:
            stats["skipped"] += 1
            continue
        res = (json.loads(row["artifacts"] or "{}") or {}).get("res")
        if res and Path(res).is_file():
            layout = parse_res(Path(res).read_text(encoding="utf-8", errors="replace"), names)
            stats["reparsed"] += 1
        else:
            layout = json.loads(row["layout"])
            layout["layer_names"] = names
            layout["metrics"] = layout_metrics(layout)
            stats["relabelled"] += 1
        if not dry_run:
            db.execute("UPDATE results SET layout=?, metrics=? WHERE event_id=?",
                       (json.dumps(layout), json.dumps(layout["metrics"]), row["event_id"]))
    if not dry_run:
        db.commit()
    db.close()
    return stats


SOLVED = ("OPTIMAL", "FEASIBLE")


def recompute_deltas(db_path: Path, dry_run: bool = False) -> dict:
    from cellgen_platform.service import _delta
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    stats = {"results": 0, "changed": 0, "gained": 0}
    for (eid,) in db.execute("SELECT DISTINCT episode_id FROM results").fetchall():
        rows = db.execute(
            "SELECT r.event_id, r.status, r.objective, r.metrics, r.delta, r.verifier, e.seq,"
            " COALESCE(json_extract(e.config_after, '$.enable_routing'), 1) AS routed FROM results r"
            " JOIN events e ON e.id = r.event_id WHERE r.episode_id=? AND r.status != 'QUERY'"
            " ORDER BY e.seq", (eid,)).fetchall()
        solved, attempt, good = None, None, None      # latest solved, latest tried, latest verified
        for r in rows:
            stats["results"] += 1
            metrics = json.loads(r["metrics"] or "{}")
            verifier = json.loads(r["verifier"] or "{}")
            passed = verifier.get("pass")
            ref = good if passed and good and (solved["verifier"].get("pass") is False) else solved
            d = _delta(ref, r["status"], r["objective"], metrics, None if solved else attempt,
                       passed=passed, routed=bool(r["routed"]))
            if d != json.loads(r["delta"] or "{}"):
                stats["changed"] += 1
                stats["gained"] += bool(d.get("feasibility_gained"))
                if not dry_run:
                    db.execute("UPDATE results SET delta=? WHERE event_id=?", (json.dumps(d), r["event_id"]))
            attempt = {"seq": r["seq"]}
            if r["status"] in SOLVED:
                solved = {"seq": r["seq"], "objective": r["objective"], "metrics": metrics,
                          "verifier": verifier, "delta": d}
                good = solved if passed else good
    if not dry_run:
        db.commit()
    db.close()
    return stats


def repair_outcomes(db_path: Path, dry_run: bool = False) -> dict:
    from cellgen_platform.service import MODELS
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    out = []
    rows = db.execute(f"SELECT id, outcome_note, tags FROM episodes WHERE status='abandoned' AND operator IN"
                      f" ({','.join('?' * len(MODELS))})", MODELS).fetchall()
    for ep in rows:
        if {"replay", "probe"} & set(json.loads(ep["tags"] or "[]")):
            continue
        best = db.execute("SELECT v.seq, r.objective FROM results r JOIN events v ON v.id=r.event_id WHERE r.episode_id=?"
                          " AND r.status IN ('OPTIMAL','FEASIBLE') AND json_extract(r.verifier,'$.pass')=1"
                          " ORDER BY r.objective IS NULL, r.objective LIMIT 1", (ep["id"],)).fetchone()
        if best is None:
            continue
        out.append({"episode": ep["id"], "step": best["seq"], "objective": best["objective"]})
        if not dry_run:
            note = (f"{ep['outcome_note'] or ''} [recorded as abandoned until repaired: step {best['seq']} is verified,"
                    f" objective {best['objective']}]").strip()
            db.execute("UPDATE episodes SET status='success', outcome_note=? WHERE id=?", (note, ep["id"]))
            db.execute("UPDATE cases SET outcome='success' WHERE episode_id=?", (ep["id"],))
    if not dry_run:
        db.commit()
    db.close()
    return {"repaired": len(out), "episodes": out}


def recount(data_dir: Path, dry_run: bool = False) -> dict:
    from dataclasses import replace
    from cellgen_platform.config import Settings
    from cellgen_platform.platform import Platform
    stats = recompute_deltas(data_dir / "episodes.sqlite", dry_run)
    if dry_run:
        return stats
    p = Platform(replace(Settings(), data_dir=data_dir))
    k = p.knowledge
    k.llm = None                         # counting only: no reflection here
    from cellgen_platform.precision import probeable
    entries = p.db.query("SELECT id, action FROM playbook WHERE action IS NOT NULL")
    ids = [r["id"] for r in entries]
    stats["void_trials"] = sum(
        p.db.execute("UPDATE precision_probes SET outcome='void' WHERE entry_id=? AND outcome IN"
                     " ('helpful','neutral','harmful')", (r["id"],)).rowcount
        for r in entries if not probeable(r["action"])[0])
    p.db.execute("UPDATE playbook SET helpful=0, harmful=0, neutral=0, evidence='[]',"
                 " status=CASE WHEN status='retired' THEN 'retired' ELSE 'candidate' END"
                 " WHERE action IS NOT NULL")
    for pid in ids:
        p.db.execute("DELETE FROM playbook_log WHERE entry_id=? AND op IN ('COUNT','STATUS')", (pid,))
    eps = p.db.query("SELECT id FROM episodes WHERE status != 'open' AND split='train'"
                     " AND tags NOT LIKE '%replay%' ORDER BY created_at")
    for r in eps:
        k.ingest(r["id"], p.service)
    stats["precision"] = k.recompute_precision()  # fired/correct/bound/data class, with probe trials kept
    rows = p.db.query("SELECT status, COUNT(*) n FROM playbook WHERE action IS NOT NULL GROUP BY status")
    stats.update({"episodes": len(eps), "action_entries": {r["status"]: r["n"] for r in rows}})
    return stats


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="cellgen_platform.migrate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rl = sub.add_parser("relabel-layers")
    rl.add_argument("--db", type=Path, default=REPO / "data" / "platform" / "episodes.sqlite")
    rl.add_argument("--engine", type=Path, default=REPO / "engine")
    rl.add_argument("--dry-run", action="store_true")
    rc = sub.add_parser("recount")
    rc.add_argument("--data", type=Path, default=REPO / "data" / "platform")
    rc.add_argument("--dry-run", action="store_true")
    ro = sub.add_parser("repair-outcomes")
    ro.add_argument("--db", type=Path, default=REPO / "data" / "platform" / "episodes.sqlite")
    ro.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    import sys
    if args.cmd == "repair-outcomes":
        print(json.dumps(repair_outcomes(args.db, args.dry_run), ensure_ascii=False, indent=1))
        return
    if args.cmd == "recount":
        print(recount(args.data, args.dry_run))
        return
    sys.path.insert(0, str(args.engine))  # metal_layers resolves presets with the engine
    if args.cmd == "relabel-layers":
        print(relabel_layers(args.db, args.engine, args.dry_run))


if __name__ == "__main__":
    main()
