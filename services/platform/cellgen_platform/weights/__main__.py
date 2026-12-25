"""Weight tier CLI (the night queue calls this).

    python -m cellgen_platform.weights list
    python -m cellgen_platform.weights export [--name N] [--no-recovery] [--from-db PATH]
    python -m cellgen_platform.weights train --name N [--dataset EXPORT] [--base B] [--epochs 2]
                                             [--max-steps 0] [--limit 0] [--lr 2e-4] [--max-seq-len 6144]
                                             [--grad-accum 16]
    python -m cellgen_platform.weights serve VERSION [--method ollama|hf]
    python -m cellgen_platform.weights eval VERSION [--n 10] [--time-limit 60] [--activate-if-pass]
    python -m cellgen_platform.weights activate VERSION | deactivate
    python -m cellgen_platform.weights night [--name night] [--n 10] [train options]   (alias: pipeline)
        = export (from a snapshot of the DB, unless --dataset) -> train on all records -> serve -> eval
          -> activate only if the gate passes

``train`` and ``pipeline`` wait for the training subprocess and stream its log.
Every command prints one JSON object on the last line.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from cellgen_platform.config import Settings

POLL_S = 5


def _platform():
    from cellgen_platform.platform import Platform
    return Platform(Settings())


def _registry(p):
    from cellgen_platform.weights import registry
    return registry(p)


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, default=str))


def _wait(w, job_id: str, echo: bool = True) -> dict:
    job, seen = w.jobs.get(job_id), 0
    while True:
        ended = job.status != "running"           # read before the log, so its last lines are printed
        lines = job.lines()
        if echo:
            for ln in lines[seen:]:
                print(ln, flush=True)
            seen = len(lines)
        if ended:
            return job.view()
        time.sleep(POLL_S)


def _train_args(ap):
    ap.add_argument("--dataset", default=None, help="export name (default: the latest)")
    ap.add_argument("--base", default=None)
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--max-steps", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--max-seq-len", type=int, default=6144)
    ap.add_argument("--grad-accum", type=int, default=16)


def _train(w, a) -> dict:
    out = w.train(a.name, a.dataset, a.base, epochs=a.epochs, max_steps=a.max_steps, limit=a.limit, lr=a.lr,
                  max_seq_len=a.max_seq_len, grad_accum=a.grad_accum)
    view = _wait(w, out["job_id"])
    return {"version": out["version"], "job": {k: view[k] for k in ("status", "returncode", "error", "step", "total")},
            "row": w.get(out["version"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cellgen_platform.weights")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    e = sub.add_parser("export")
    e.add_argument("--name", default=None)
    e.add_argument("--no-recovery", action="store_true")
    e.add_argument("--no-synth", action="store_true", help="only episodes with a stored dialogue")
    e.add_argument("--from-db", default=None, help="export from a snapshot of this DB (default: the live DB)")
    t = sub.add_parser("train")
    t.add_argument("--name", required=True)
    _train_args(t)
    s = sub.add_parser("serve")
    s.add_argument("version")
    s.add_argument("--method", default=None, choices=("ollama", "hf"))
    v = sub.add_parser("eval")
    v.add_argument("version")
    v.add_argument("--n", type=int, default=10)
    v.add_argument("--time-limit", type=int, default=60)
    v.add_argument("--activate-if-pass", action="store_true")
    act = sub.add_parser("activate")
    act.add_argument("version")
    sub.add_parser("deactivate")
    pl = sub.add_parser("night", aliases=["pipeline"])
    pl.add_argument("--name", default="night")
    pl.add_argument("--n", type=int, default=10)
    pl.add_argument("--time-limit", type=int, default=60)
    pl.add_argument("--eval-minutes", type=float, default=45,
                    help="start no new evaluation task after this; the gate needs 5 finished tasks")
    pl.add_argument("--method", default=None, choices=("ollama", "hf"))
    _train_args(pl)
    a = ap.parse_args(argv)

    if a.cmd == "export":
        s = Settings()
        from cellgen_platform.weights import export_from_copy
        man = export_from_copy(a.from_db or s.db_path, s.exports_dir / "sft", name=a.name,
                               include_recovery=not a.no_recovery, engine_src=s.engine_src, netlist_dir=s.netlist_dir,
                               include_synth=not a.no_synth)
        _print({k: man[k] for k in ("name", "records", "path", "counts", "episodes")})
        return 0

    p = _platform()
    w = _registry(p)
    if a.cmd == "list":
        _print(w.summary())
    elif a.cmd == "train":
        out = _train(w, a)
        _print(out)
        return 0 if out["row"]["status"] == "trained" else 1
    elif a.cmd == "serve":
        _print(w.serve(a.version, a.method))
    elif a.cmd == "eval":
        from cellgen_platform.weights import evaluate
        out = evaluate(p, a.version, a.n, time_limit=a.time_limit)
        if a.activate_if_pass and out["decision"] == "promoted":
            out["activated"] = w.activate(a.version)["ollama_model"]
        _print({k: v for k, v in out.items() if k != "metrics"} | {"metrics": {
            k: v for k, v in out["metrics"].items() if k != "tasks"}})
    elif a.cmd == "activate":
        _print(w.activate(a.version))
    elif a.cmd == "deactivate":
        _print({"deactivated": w.deactivate()})
    elif a.cmd in ("night", "pipeline"):
        from cellgen_platform.weights import evaluate, export_from_copy
        s = p.settings
        stamp = time.strftime("%Y%m%d-%H%M")
        man = w.manifest(a.dataset) if a.dataset else export_from_copy(
            s.db_path, s.exports_dir / "sft", name=f"{a.name}-{stamp}", engine_src=s.engine_src,
            netlist_dir=s.netlist_dir)
        print(f"export {man['name']}: {man['records']} records", flush=True)
        a.dataset = man["name"]
        tr = _train(w, a)
        if tr["row"]["status"] != "trained":
            _print({"stage": "train", "failed": True, **tr})
            return 1
        version = tr["version"]
        row = w.serve(version, a.method)
        if not row.get("serve_check", {}).get("tool_calls_parsed"):
            _print({"stage": "serve", "version": version, "failed": True, "serve_check": row.get("serve_check")})
            return 1
        ev = evaluate(p, version, a.n, time_limit=a.time_limit, budget_s=a.eval_minutes * 60)
        activated = None
        if ev["decision"] == "promoted":
            activated = w.activate(version)["ollama_model"]
        _print({"stage": "done", "version": version, "records": man["records"], "train": tr["row"]["train"],
                "decision": ev["decision"], "reason": ev["reason"], "activated": activated})
    return 0


if __name__ == "__main__":
    sys.exit(main())
