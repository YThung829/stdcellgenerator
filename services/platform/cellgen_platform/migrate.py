"""One-off data migrations for the episode database.

    python -m cellgen_platform.migrate relabel-layers [--db PATH] [--dry-run]

relabel-layers: results recorded before layouts carried their process's
layer names labelled wirelength by routing index ("M0" was really PC on
FinFET, "M2" was M1), and QFET placements were dropped by the parser (an
extra Z column), so their width read 0. Re-parse each result from its .res
artifact when the file is still there (else from the stored segments), with
the episode preset's metal layer names, and rewrite layout and metrics.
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


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="cellgen_platform.migrate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rl = sub.add_parser("relabel-layers")
    rl.add_argument("--db", type=Path, default=REPO / "data" / "platform" / "episodes.sqlite")
    rl.add_argument("--engine", type=Path, default=REPO / "engine")
    rl.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    import sys
    sys.path.insert(0, str(args.engine))  # metal_layers resolves presets with the engine
    if args.cmd == "relabel-layers":
        print(relabel_layers(args.db, args.engine, args.dry_run))


if __name__ == "__main__":
    main()
