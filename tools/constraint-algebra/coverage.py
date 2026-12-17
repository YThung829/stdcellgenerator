#!/usr/bin/env python3
"""積木覆蓋率：現有 built-in constraint 有多少比例能用代數組出來。

重算方式::

    python tools/constraint-algebra/coverage.py          # 摘要
    python tools/constraint-algebra/coverage.py --verify # 對照原始碼，確認沒漏沒多
    python tools/constraint-algebra/coverage.py --list needs_primitive

分類寫在 coverage.json，每一筆都附代數式或缺的 primitive 名稱，可逐條覆核。
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DATA = HERE / "coverage.json"
TIER_ORDER = ("expressible", "needs_primitive", "skeleton", "infra")


def load() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def scan_source() -> set[str]:
    """The apply()-gated constraints, read back out of the three architectures."""
    out = subprocess.run(
        ["grep", "-ho", r"apply(self, [a-z]*\.[a-z0-9_]*",
         *[str(REPO / f"engine/src/cellgen/archit/{t}/main.py")
           for t in ("FinFET", "CFET", "QFET")]],
        capture_output=True, text=True, check=True).stdout
    return {re.sub(r"^apply\(self, ", "", ln) for ln in out.split("\n") if ln.strip()}


def verify(doc: dict) -> int:
    real, mine = scan_source(), {c["id"] for c in doc["constraints"]}
    extra, missing = sorted(mine - real), sorted(real - mine)
    for i in extra:
        print(f"FAIL  classified but not in source: {i}")
    for i in missing:
        print(f"FAIL  in source but not classified: {i}")
    if extra or missing:
        return 1
    print(f"  ok  {len(real)} constraints; classification matches the source exactly")
    return 0


def summarise(doc: dict) -> None:
    cs = doc["constraints"]
    tiers = Counter(c["tier"] for c in cs)
    total = len(cs)

    # The algebra is only responsible for the rule layer. Skeleton constraints
    # define what placement/routing MEAN and infra is not constraints at all --
    # counting them in the denominator would flatter or punish the result for
    # no reason.
    scope = tiers["expressible"] + tiers["needs_primitive"]

    print(f"\n{doc['experiment']}  ——  {total} 個 built-in constraint\n")
    label = {"expressible": "可組合（不必寫 code）", "needs_primitive": "需補 primitive",
             "skeleton": "模型骨架（設計上不進代數）", "infra": "非 constraint（建變數/剪域/目標界）"}
    for t in TIER_ORDER:
        n = tiers[t]
        print(f"  {label[t]:<34} {n:>3}  {n/total:>5.0%}")

    print(f"\n  代數該負責的範圍（可組合 + 需補）    {scope:>3}  {scope/total:>5.0%} of all")
    print(f"  其中靠組合即可                      "
          f"{tiers['expressible']:>3}  {tiers['expressible']/scope:>5.0%} of scope   <- 覆蓋率")

    need = Counter(p for c in cs for p in c.get("needs", []))
    print(f"\n  要補的 primitive 共 {len(need)} 個，擋住 {tiers['needs_primitive']} 條 constraint：")
    for p, n in need.most_common():
        print(f"    {p:<16} 擋住 {n} 條")

    used = Counter(u for c in cs for u in c.get("uses", []))
    print(f"\n  可組合的那些實際用到 {len(used)} 個 primitive：")
    print("    " + "  ".join(f"{p}({n})" for p, n in used.most_common()))


def roadmap(doc: dict) -> None:
    """Which primitives to build first, by how many constraints each set unlocks.

    A constraint is unlocked only when EVERY primitive it needs exists, so this
    cannot be read off the per-primitive tally -- those double-count the
    constraints that need two.
    """
    scope = [c for c in doc["constraints"]
             if c["tier"] in ("expressible", "needs_primitive")]
    base = sum(1 for c in scope if c["tier"] == "expressible")
    blocked = [c for c in scope if c["tier"] == "needs_primitive"]
    prims = sorted({p for c in blocked for p in c["needs"]})

    print(f"\n  起點：{base}/{len(scope)} = {base/len(scope):.0%}\n")
    for k in range(1, len(prims) + 1):
        best = max((( combo, sum(1 for c in blocked if set(c["needs"]) <= set(combo)))
                    for combo in itertools.combinations(prims, k)),
                   key=lambda x: x[1])
        combo, n = best
        print(f"  +{k} 個  {', '.join(combo):<48} 解鎖 {n:>2} 條 -> {(base+n)/len(scope):>4.0%}")
        if base + n == len(scope):
            break


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verify", action="store_true", help="對照原始碼")
    ap.add_argument("--list", metavar="TIER", choices=TIER_ORDER, help="列出某一類")
    ap.add_argument("--roadmap", action="store_true", help="先做哪些 primitive 最划算")
    a = ap.parse_args()
    doc = load()

    if a.verify:
        return verify(doc)
    if a.roadmap:
        roadmap(doc)
        return 0
    if a.list:
        for c in doc["constraints"]:
            if c["tier"] == a.list:
                tail = (" -> " + c["expr"]) if "expr" in c else (
                    "  needs: " + ", ".join(c["needs"]) if "needs" in c else "")
                print(f"  {c['id']}{tail}")
        return 0
    summarise(doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
