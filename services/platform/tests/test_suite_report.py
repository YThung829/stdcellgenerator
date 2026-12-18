"""The scenario-suite report renders from stored results alone (no API)."""

import json

from cellgen_platform.suite import CATALOG, render, summarize


def test_summarize_reads_a_solve_and_an_error():
    solve = {"result": {"status": "OPTIMAL", "objective": 3040.0, "solver_objective": 3012.0, "walltime": 3.1,
                        "metrics": {"via_count": 9, "wirelength": 500, "cell_width": 135.0},
                        "verifier": {"pass": False, "checks": {"routed": {"pass": False}, "solver": {"pass": True}},
                                     "model_gaps": []}}}
    s = summarize(solve)
    assert s["score"] == 3040.0 and s["solver_objective"] == 3012.0 and s["failing_checks"] == ["routed"]
    assert summarize({"_error": 422, "detail": "not pinned"}) == {"error": "not pinned"}
    assert summarize({"response": {}}) == {"query": True}


def test_report_renders_coverage_from_results():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    results = {"run_id": "t", "started": "x", "finished": "y", "versions": {"engine": "abc"}, "llm": {"model": "m"},
               "scenarios": {
                   "SC01": {"id": "SC01", "title": "baseline", "maps": ["S7"], "kind": "baseline", "cases": [
                       {"case": {"cell": "INV_X1"}, "episodes": ["ep_1"],
                        "steps": [{"action": "solve_full", "verified": True}],
                        "checks": [{"name": "c", "pass": True}],
                        "observations": {"status": "OPTIMAL", "score": 1020, "via": 2, "width": 90, "walltime": 1.0}}]},
                   "SC03": {"id": "SC03", "title": "m0", "maps": ["S7"], "kind": "m0_cut", "cases": [
                       {"case": {"cell": "AOI21_X1"}, "episodes": ["ep_2"], "steps": [{"action": "load_cell"}],
                        "checks": [{"name": "c", "pass": False, "actual": "x"}],
                        "observations": {"reference_4T": {"status": "OPTIMAL", "score": 5067},
                                         "ladder": [{"rung": "solve_full", "status": "INFEASIBLE", "score": None,
                                                     "verified": False, "failing": ["solver"]}],
                                         "rescued_by": None}}]},
                   "SC20": {"id": "SC20", "title": "explore", "maps": ["S11"], "skipped": "full_only", "cases": []},
               }}
    ui = {"tester": "t", "viewport": "v", "episodes_created": ["ep_9"],
          "scenarios": [{"id": "U02", "result": "pass", "observed": "ok",
                         "guide_issues": [{"section": "§7", "issue": "missing", "severity": "minor"}]}]}
    md = render(results, catalog, ui)
    assert "1/2" in md                      # one of two checks passed
    assert "**沒救回**" in md               # unrescued M0 cut is called out
    assert "`load_cell`×1" in md and "`solve_full`×1" in md
    assert "| S7 |" in md and "U02:pass" in md
    assert "FinFET_3T_SH" in md             # the cut preset appears in the cell grid
