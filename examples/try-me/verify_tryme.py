"""Check every try-me netlist once, the same way stations 1 -> 4 do.

It runs the platform on a SEPARATE data folder (never data/platform), with
the real engine: save netlist -> open episode -> solve_full -> verifier.

    cd services/platform
    $env:PYTHONUTF8=1
    ..\..\.venv\Scripts\python.exe ..\..\examples\try-me\verify_tryme.py <scratch-folder> [time_limit]

Prints one JSON line per file and writes <scratch-folder>/tryme.json.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
scratch = Path(sys.argv[1]).resolve()
time_limit = int(sys.argv[2]) if len(sys.argv) > 2 else 60
os.environ["CELLGEN_PLATFORM_DATA"] = str(scratch)
os.environ["CELLGEN_MAX_PARALLEL_SOLVES"] = "1"
os.environ["PYTHONUTF8"] = "1"

from cellgen_platform.config import Settings  # noqa: E402
from cellgen_platform.platform import Platform  # noqa: E402

svc = Platform(Settings()).service
report = {}
for f in sorted(HERE.glob("*.cdl")):
    meta = svc.save_netlist(f.read_text(encoding="utf-8"), f.stem, confidential=True)
    cell = meta["cells"][0]
    ep = svc.create_episode(task=f"try-me {f.name}", operator="human",
                            config={"preset": "FinFET_4T_SH", "cell": cell,
                                    "netlist_id": meta["id"], "time_limit": time_limit})
    netlist = svc.state(ep["id"]).get("netlist") or {}
    t0 = time.time()
    r = svc.execute(ep["id"], "solve_full", {})["result"]
    v = r["verifier"]
    m = r.get("metrics") or {}
    row = {
        "file": f.name, "cell": cell, "transistors": netlist.get("transistors"),
        "status": r["status"], "score": r["objective"], "walltime_s": r["walltime"],
        "elapsed_s": round(time.time() - t0, 1), "verifier_pass": v.get("pass"),
        "checks": {k: c.get("pass") for k, c in v.get("checks", {}).items()},
        "metrics": {k: m.get(k) for k in ("cell_width", "via_count", "wirelength") if k in m},
        "error": r.get("error"),
    }
    svc.close(ep["id"], "success" if v.get("pass") else "abandoned", "try-me verification")
    report[f.name] = row
    print(json.dumps(row, ensure_ascii=False, default=str), flush=True)
(scratch / "tryme.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str),
                                    encoding="utf-8")
