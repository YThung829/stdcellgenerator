"""Scenario suite: a reusable end-to-end test of the running platform.

    python -m cellgen_platform.suite run --run-id 20261218-1 [--only SC01,SC03] [--full]
    python -m cellgen_platform.suite report --run-id 20261218-1

The suite drives the platform only through its HTTP API, the same door the
web UI and the MCP server use, so it tests the deployment as users meet it.
Scenarios and their cell/parameter matrices live in
``services/platform/scenarios/catalog.json``; extending the suite is adding a
case there (or a new ``kind`` handler here).

Everything a run produces is kept:

* every episode it opens is tagged ``suite`` and ``suite:<run_id>`` (and put
  in the test split unless the scenario says otherwise, so suite runs never
  feed the playbook, the case library or the training exports);
* ``<data>/suite-runs/<run_id>/results.json`` -- every step, check and
  observation, written after each scenario so a partial run survives;
* ``<data>/suite-runs/<run_id>/report.md`` -- the human report, merged with
  ``ui-results.json`` from the browser test when present.

Checks are claims the platform must keep (``pass``/``fail``). Observations
are facts worth reporting that are not pass/fail (which rescue worked, how
long a solve took).
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from cellgen_platform.config import REPO_ROOT, Settings

CATALOG = REPO_ROOT / "services" / "platform" / "scenarios" / "catalog.json"
SOLVED = {"OPTIMAL", "FEASIBLE"}


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 900):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8")
                if "json" not in (r.headers.get("Content-Type") or ""):
                    return {"text": text}  # e.g. /agent/brief answers in plain text
                return json.loads(text or "null")
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(text).get("detail", text)
            except Exception:
                detail = text
            return {"_error": e.code, "detail": detail if isinstance(detail, str) else json.dumps(detail)}

    get = lambda self, p, **kw: self.call("GET", p, **kw)  # noqa: E731
    post = lambda self, p, b=None, **kw: self.call("POST", p, b if b is not None else {}, **kw)  # noqa: E731


def summarize(resp: dict) -> dict:
    """One line per step: what the report needs, nothing else."""
    if "_error" in resp:
        return {"error": resp["detail"][:300]}
    if "response" in resp:
        return {"query": True}
    r = resp.get("result")
    if not r:
        return {"applied": True}
    v = r.get("verifier") or {}
    m = r.get("metrics") or {}
    failing = [k for k, c in (v.get("checks") or {}).items() if c.get("pass") is False]
    return {"status": r.get("status"), "score": r.get("objective"), "solver_objective": r.get("solver_objective"),
            "via": m.get("via_count"), "wirelength": m.get("wirelength"), "width": m.get("cell_width"),
            "verified": v.get("pass"), "failing_checks": failing,
            "model_gaps": len(v.get("model_gaps") or []), "walltime": r.get("walltime")}


class Run:
    def __init__(self, api: Api, run_id: str, out_dir: Path, catalog: dict):
        self.api, self.run_id, self.out_dir, self.catalog = api, run_id, out_dir, catalog
        self.defaults = catalog["defaults"]
        path = out_dir / "results.json"
        self.results = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {
            "run_id": run_id, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "scenarios": {}}

    # ------------------------------------------------------------- plumbing
    def save(self):
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.results["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (self.out_dir / "results.json").write_text(json.dumps(self.results, ensure_ascii=False, indent=1),
                                                   encoding="utf-8")

    def episode(self, case: dict, sc: dict, task: str, operator: str = "human", **extra) -> str:
        cfg = {"preset": case.get("preset", self.defaults["preset"]), "cell": case.get("cell"),
               "time_limit": self.defaults["time_limit"], **extra.pop("config", {})}
        body = {"task": task, "operator": operator, "config": cfg,
                "split": case.get("split", sc.get("split", self.defaults["split"])),
                "tags": ["suite", f"suite:{self.run_id}", sc["id"]], **extra}
        out = self.api.post("/episodes", body)
        if "_error" in out:
            raise RuntimeError(f"cannot open episode: {out['detail']}")
        return out["id"]

    def act(self, case_rec: dict, ep: str, action: str, params: dict | None = None, operator: str = "human",
            note: str = "") -> dict:
        t = time.time()
        resp = self.api.post(f"/episodes/{ep}/actions",
                             {"action": action, "params": params or {}, "operator": operator, "note": note})
        step = {"episode": ep, "action": action, "params": params or {}, **summarize(resp),
                "http_seconds": round(time.time() - t, 1)}
        case_rec["steps"].append(step)
        return step

    @staticmethod
    def check(case_rec: dict, name: str, ok: bool, actual=None):
        case_rec["checks"].append({"name": name, "pass": bool(ok), "actual": actual})
        return ok

    def poll(self, path: str, done=lambda v: v.get("status") not in ("running", "queued", "starting"),
             limit: float = 900, every: float = 5):
        t = time.time()
        while True:
            v = self.api.get(path)
            if "_error" in v or done(v) or time.time() - t > limit:
                return v
            time.sleep(every)

    def stats(self) -> dict:
        return self.api.get("/stats")

    # ------------------------------------------------------------- running
    def run(self, only: set[str] | None, full: bool):
        meta = self.api.get("/meta")
        self.results["versions"] = meta.get("versions")
        self.results["llm"] = meta.get("llm")
        self.ctx: dict = {}
        for sc in self.catalog["scenarios"]:
            if only and sc["id"] not in only:
                continue
            if sc.get("full_only") and not full:
                self.results["scenarios"][sc["id"]] = {"id": sc["id"], "title": sc["title"], "maps": sc["maps"],
                                                       "skipped": "full_only (rerun with --full)", "cases": []}
                continue
            handler = getattr(self, f"k_{sc['kind']}")
            print(f"== {sc['id']} {sc['title']}", flush=True)
            rec = {"id": sc["id"], "title": sc["title"], "maps": sc["maps"], "kind": sc["kind"],
                   "started": time.strftime("%H:%M:%S"), "cases": []}
            self.results["scenarios"][sc["id"]] = rec
            for case in sc["cases"]:
                crec = {"case": case, "steps": [], "checks": [], "observations": {}, "episodes": []}
                rec["cases"].append(crec)
                try:
                    handler(sc, case, crec)
                except Exception as exc:  # a broken case must not stop the suite
                    crec["checks"].append({"name": "case ran without crashing", "pass": False,
                                           "actual": f"{type(exc).__name__}: {exc}"})
                eps = sorted({s["episode"] for s in crec["steps"] if s.get("episode")} | set(crec["episodes"]))
                crec["episodes"] = eps
                passed = sum(c["pass"] for c in crec["checks"])
                print(f"   {json.dumps(case, ensure_ascii=False)[:70]}  checks {passed}/{len(crec['checks'])}",
                      flush=True)
                self.save()
            rec["finished"] = time.strftime("%H:%M:%S")
            self.save()
        self.results["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save()

    def _close(self, ep: str, crec: dict, verified: bool, summary: str):
        self.act(crec, ep, "finish", {"outcome": "success" if verified else "abandoned", "summary": summary})

    # ------------------------------------------------------------- kinds
    def k_baseline(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: baseline full solve")
        s = self.act(crec, ep, "solve_full")
        self.check(crec, "solve returns a status", bool(s.get("status")), s.get("status") or s.get("error"))
        if s.get("status") in SOLVED:
            self.check(crec, "a solved layout is verified", s.get("verified") is True, s.get("failing_checks"))
        crec["observations"] = {"status": s.get("status"), "score": s.get("score"), "via": s.get("via"),
                                "width": s.get("width"), "walltime": s.get("walltime")}
        self.ctx.setdefault("baseline", {})[(case.get("preset", self.defaults["preset"]), case["cell"])] = s
        self._close(ep, crec, s.get("verified") is True, "baseline")

    def k_two_stage(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: place first, then route")
        gaps0 = self.stats().get("model_gaps")
        p = self.act(crec, ep, "solve_placement_only")
        self.check(crec, "placement-only solves", p.get("status") in SOLVED, p.get("status"))
        self.check(crec, "placement-only fails verification only on 'routed'",
                   p.get("verified") is False and p.get("failing_checks") == ["routed"], p.get("failing_checks"))
        self.check(crec, "placement-only files no model gap", self.stats().get("model_gaps") == gaps0,
                   self.stats().get("model_gaps"))
        r = self.act(crec, ep, "route_with_placement")
        obs = {"placement_seconds": p.get("walltime"), "route_status": r.get("status"), "route_score": r.get("score")}
        final = r
        if r.get("verified") is not True:
            self.act(crec, ep, "unfix_instances", {"names": []})
            final = self.act(crec, ep, "solve_full")
            obs["recovered_by"] = "unfix_instances [] + solve_full"
            obs["recovered_status"] = final.get("status")
        self.check(crec, "episode ends with a verified layout", final.get("verified") is True, final.get("status"))
        base = self.ctx.get("baseline", {}).get((case.get("preset", self.defaults["preset"]), case["cell"]))
        if base:
            obs["baseline_score"] = base.get("score")
        obs["final_score"] = final.get("score")
        crec["observations"] = obs
        self.ctx.setdefault("two_stage_eps", []).append(ep)
        self._close(ep, crec, final.get("verified") is True, "two-stage")

    def k_m0_cut(self, sc, case, crec):
        cut = sc["cut_preset"]
        # The process is fixed per episode: the full-track reference is its own episode.
        ref_ep = self.episode(case, sc, "suite: reference at the full track count")
        ref = self.act(crec, ref_ep, "solve_full", note="reference at the full track count")
        self._close(ref_ep, crec, ref.get("verified") is True, "M0 cut reference")
        ep = self.episode({**case, "preset": cut}, sc, "suite: cut M0 tracks and recover")
        rejected = self.act(crec, ep, "load_cell", {"cell": case["cell"], "preset": self.defaults["preset"]},
                            note="try to switch back to the roomier process")
        self.check(crec, "switching to a roomier process is refused", bool(rejected.get("error")),
                   rejected.get("error"))
        rungs = []
        rescued = None
        for rung in sc["ladder"]:
            for action, params in rung["steps"]:
                self.act(crec, ep, action, params, note=f"ladder: {rung['rung']}")
            last = crec["steps"][-1]
            if not rung["steps"] or rung["steps"][-1][0] in ("enable_dummy_slots", "set_solver_option",
                                                             "relax_rule"):
                last = self.act(crec, ep, "solve_full", note=f"ladder: {rung['rung']}")
            rungs.append({"rung": rung["rung"], "status": last.get("status"), "score": last.get("score"),
                          "verified": last.get("verified"), "failing": last.get("failing_checks"),
                          "width": last.get("width"), "walltime": last.get("walltime")})
            if rung["rung"] == "relax_rule_m0_pin_separation" and last.get("status") in SOLVED:
                self.check(crec, "relaxed rule cannot produce a verified layout",
                           last.get("verified") is False and "rules_intact" in (last.get("failing_checks") or []),
                           last.get("failing_checks"))
            if last.get("verified") is True:
                rescued = rung["rung"]
                break
            if rung["rung"] == "two_stage":
                # route_with_placement pinned the placement; free it for the next rung
                self.act(crec, ep, "unfix_instances", {"names": []}, note="ladder: release pins")
        crec["observations"] = {"reference_4T": {"status": ref.get("status"), "score": ref.get("score"),
                                                 "width": ref.get("width")},
                                "ladder": rungs, "rescued_by": rescued}
        self.check(crec, "every rung returns a status", all(r["status"] for r in rungs), [r["status"] for r in rungs])
        self._close(ep, crec, rescued is not None, f"M0 cut; rescued by {rescued}")

    def k_m0_probe(self, sc, case, crec):
        rows = []
        for probe in sc["probes"]:
            ep = self.episode(case, sc, f"suite: M0 cut, probe {probe['probe']} on its own")
            crec["episodes"].append(ep)
            for action, params in probe["steps"]:
                self.act(crec, ep, action, params, note=f"probe: {probe['probe']}")
            r = self.act(crec, ep, "solve_full", note=f"probe: {probe['probe']}")
            rows.append({"probe": probe["probe"], "status": r.get("status"), "score": r.get("score"),
                         "width": r.get("width"), "via": r.get("via"), "verified": r.get("verified"),
                         "failing": r.get("failing_checks"), "walltime": r.get("walltime"), "episode": ep})
            if probe.get("breaks_rule") and r.get("status") in SOLVED:
                # Switching a design rule off by any route must not pass verification.
                self.check(crec, f"{probe['probe']}: a layout without {probe['breaks_rule']} is not verified",
                           r.get("verified") is False, r.get("failing_checks"))
            self._close(ep, crec, r.get("verified") is True, f"M0 probe {probe['probe']}")
        crec["observations"] = {"probes": rows}
        self.check(crec, "every probe returns a status", all(x["status"] for x in rows), [x["status"] for x in rows])

    def k_weights(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: weights are knobs, not the grade")
        a = self.act(crec, ep, "solve_full")
        self.act(crec, ep, "set_objective_weights", case["weights"])
        b = self.act(crec, ep, "solve_full")
        same_layout = (a.get("via"), a.get("wirelength")) == (b.get("via"), b.get("wirelength"))
        crec["observations"] = {"before": a, "after": b, "same_layout": same_layout}
        if same_layout:
            self.check(crec, "same layout keeps the same score", a.get("score") == b.get("score"),
                       [a.get("score"), b.get("score")])
        self.check(crec, "solver objective reflects the new weights",
                   a.get("solver_objective") != b.get("solver_objective") or not same_layout,
                   [a.get("solver_objective"), b.get("solver_objective")])
        self.ctx.setdefault("weights_eps", []).append(ep)
        self._close(ep, crec, b.get("verified") is True, "weights")

    def k_relax_rule(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: a relaxed rule is not a result")
        self.act(crec, ep, "solve_full")
        self.act(crec, ep, "relax_rule", {"rule_id": case["rule"]})
        r = self.act(crec, ep, "solve_full")
        if r.get("status") in SOLVED:
            self.check(crec, "verifier rejects the relaxed solve (rules_intact)",
                       r.get("verified") is False and "rules_intact" in r.get("failing_checks", []),
                       r.get("failing_checks"))
        self.act(crec, ep, "restore_rule", {"rule_id": case["rule"]})
        back = self.act(crec, ep, "solve_full")
        self.check(crec, "restoring the rule restores a verified layout", back.get("verified") is True,
                   back.get("status"))
        crec["observations"] = {"relaxed": r, "restored": back}
        self._close(ep, crec, back.get("verified") is True, "relax/restore")

    def k_pinning(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: pinning")
        self.act(crec, ep, "solve_full")
        self.act(crec, ep, "route_with_placement")
        bad = self.act(crec, ep, "unfix_instances", {"names": ["NOT_A_TRANSISTOR"]})
        self.check(crec, "unfix of an unknown name is an error that lists the pinned names",
                   "not pinned" in (bad.get("error") or ""), bad.get("error"))
        self.act(crec, ep, "unfix_instances", {"names": []})
        st = self.api.get(f"/episodes/{ep}")
        pinned = (st.get("state") or {}).get("config", {}).get("pinned")
        self.check(crec, "names=[] releases every pin", not pinned, pinned)
        f = self.act(crec, ep, "solve_full")
        self.check(crec, "a free solve after release is verified", f.get("verified") is True, f.get("status"))
        self._close(ep, crec, f.get("verified") is True, "pinning")

    def k_window(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: resolve a window")
        a = self.act(crec, ep, "solve_full")
        w = self.act(crec, ep, "resolve_window", {"x_min": case["x_min"], "x_max": case["x_max"]})
        self.check(crec, "window solve returns a status", bool(w.get("status")), w.get("status") or w.get("error"))
        crec["observations"] = {"before": a.get("score"), "window_status": w.get("status"),
                                "window_score": w.get("score"), "verified": w.get("verified")}
        self._close(ep, crec, (w.get("verified") or a.get("verified")) is True, "window")

    def k_sweep(self, sc, case, crec):
        job = self.api.post("/sweeps", {"cell": case["cell"], "preset": case.get("preset", self.defaults["preset"]),
                                        "variants": case["variants"]})
        if not self.check(crec, "sweep starts", "_error" not in job, job.get("detail")):
            return
        crec["episodes"].append(job["episode_id"])
        v = self.poll(f"/jobs/{job['id']}")
        rows = (v.get("summary") or {}).get("rows", [])
        self.check(crec, "sweep finishes", v.get("status") == "done", v.get("status"))
        self.check(crec, "one row per variant", len(rows) == len(case["variants"]), len(rows))
        crec["observations"] = {"anchor": (v.get("summary") or {}).get("anchor_objective"),
                                "rows": [{k: r.get(k) for k in ("variant", "status", "objective", "via_count",
                                                                "wirelength", "verifier")} for r in rows]}

    def k_netlist(self, sc, case, crec):
        up = self.api.post("/netlists", {"name": case["name"], "text": case["text"], "confidential": True})
        if not self.check(crec, "netlist uploads", "_error" not in up, up.get("detail")):
            return
        nid = up.get("id") or up.get("netlist_id")
        cells = self.api.get(f"/cells?preset={self.defaults['preset']}&netlist_id={nid}").get("cells", [])
        self.check(crec, "uploaded subckt is listed", any(c["cell"] == case["subckt"] for c in cells),
                   [c["cell"] for c in cells])
        refused = self.api.post("/episodes", {"task": "x", "operator": "cloud_model", "confidential": True,
                                              "config": {"cell": case["subckt"], "netlist_id": nid}})
        self.check(crec, "cloud operator is refused a confidential design", "_error" in refused,
                   refused.get("detail") or refused.get("id"))
        ep = self.episode({"cell": case["subckt"]}, sc, "suite: netlist to layout",
                          config={"netlist_id": nid}, confidential=True)
        s = self.act(crec, ep, "solve_full")
        self.check(crec, "netlist solves to a verified layout", s.get("verified") is True, s.get("status"))
        self.ctx["confidential"] = {"netlist": nid, "episode": ep}
        crec["observations"] = {"netlist_id": nid, "solve": s}
        self._close(ep, crec, s.get("verified") is True, "netlist")

    def _agent(self, sc, case, crec, policy: str):
        ep = self.episode(case, sc, "把線長和 via 數壓低，最後要通過驗證。",
                          operator="local_model" if policy == "llm" else "auto_explore")
        crec["episodes"].append(ep)
        run = self.api.post("/agent/runs", {"episode_id": ep, "policy": policy, "max_steps": sc.get("max_steps", 8)})
        if not self.check(crec, "agent run starts", "_error" not in run, run.get("detail")):
            return
        v = self.poll(f"/agent/runs/{run['id']}", limit=720, every=10)
        if v.get("status") == "running":
            self.api.post(f"/agent/runs/{run['id']}/stop")
            v = self.poll(f"/agent/runs/{run['id']}", limit=120)
        self.check(crec, "agent run ends by itself", v.get("status") == "done", v.get("status"))
        detail = self.api.get(f"/episodes/{ep}")
        steps = []
        for e in detail.get("events", []):
            if e.get("kind") != "action":
                continue
            r = e.get("result") or {}
            steps.append({"seq": e["seq"], "action": e["action"], "params": e.get("params"),
                          "status": r.get("status"), "score": r.get("objective"),
                          "verified": (r.get("verifier") or {}).get("pass")})
        best = [s for s in steps if s["verified"]]
        crec["observations"] = {"run": run["id"], "status": v.get("status"), "steps": steps,
                                "episode_status": detail.get("status"),
                                "best_verified_score": min((s["score"] for s in best if s["score"]), default=None),
                                "error": v.get("error")}
        self.check(crec, "episode is closed", detail.get("status") != "open", detail.get("status"))
        self.ctx.setdefault("agent_eps", []).append(ep)

    def k_agent(self, sc, case, crec):
        self._agent(sc, case, crec, "llm")

    def k_scripted(self, sc, case, crec):
        self._agent(sc, case, crec, "scripted")

    def k_override(self, sc, case, crec):
        ep = self.episode(case, sc, "suite: human overrides the agent", operator="local_model")
        self.act(crec, ep, "solve_placement_only", operator="local_model")
        t = time.time()
        o = self.api.post(f"/episodes/{ep}/override",
                          {"rejected": {"action": "solve_placement_only", "params": {}},
                           "chosen": {"action": "solve_full", "params": {}},
                           "note": "suite: a full solve is cheap for this cell"})
        step = {"episode": ep, "action": "override→solve_full", **summarize(o), "http_seconds": round(time.time() - t, 1)}
        crec["steps"].append(step)
        self.check(crec, "override executes the chosen action", step.get("status") in SOLVED, step)
        tk = self.api.post(f"/episodes/{ep}/take-over")
        self.check(crec, "take-over is accepted", "_error" not in tk, tk.get("detail"))
        detail = self.api.get(f"/episodes/{ep}")
        kinds = [e["kind"] for e in detail.get("events", [])]
        self.check(crec, "override event is recorded", "override" in kinds, kinds)
        self.check(crec, "episode is tagged taken_over", "taken_over" in (detail.get("tags") or []), detail.get("tags"))
        self._close(ep, crec, step.get("verified") is True, "override + take-over")

    def k_replay(self, sc, case, crec):
        src = (self.ctx.get("weights_eps") or self._suite_eps(case["of"]))[:1]
        if not self.check(crec, "an episode to replay exists", bool(src), src):
            return
        t = time.time()
        r = self.api.post(f"/episodes/{src[0]}/replay", timeout=1800)
        rows = r.get("steps") or []
        self.check(crec, "replay reproduces every step", r.get("reproduced") is True, r.get("reproduced"))
        crec["episodes"] = [src[0]] + ([r["replay_episode"]] if r.get("replay_episode") else [])
        crec["observations"] = {"source": src[0], "replay_episode": r.get("replay_episode"),
                                "compared_steps": len(rows), "seconds": round(time.time() - t, 1)}

    def _suite_eps(self, sc_id: str) -> list[str]:
        rec = self.results["scenarios"].get(sc_id) or {}
        return [e for c in rec.get("cases", []) for e in c.get("episodes", [])]

    def k_knowledge(self, sc, case, crec):
        hits = self.api.get(f"/knowledge/search?q={urllib.request.quote(case['query'])}")
        n = len(hits.get("hits", [])) if isinstance(hits, dict) else 0
        self.check(crec, "search answers", "_error" not in hits, hits.get("detail"))
        eps = self._suite_eps("SC02") or self._suite_eps("SC01")
        obs = {"hits": n, "kinds": sorted({h.get("kind", "?") for h in hits.get("hits", [])})}
        if eps:
            brief = self.api.get(f"/agent/brief/{eps[0]}")
            rank = self.api.get(f"/predictor/rank/{eps[0]}")
            self.check(crec, "agent brief is available", "_error" not in brief and bool(brief.get("text")),
                       brief.get("detail"))
            self.check(crec, "predictor ranking is available", "_error" not in rank, rank.get("detail"))
            ranking = rank.get("ranking") or rank.get("candidates") or []
            obs["ranked_candidates"] = len(ranking)
            obs["informative_rows"] = sum(1 for x in ranking
                                          if (x.get("expected_rel_delta") or 0) != 0 or x.get("p_feasible") is not None)
        crec["observations"] = obs

    def k_ingest(self, sc, case, crec):
        before = self.stats()
        ep = self.episode(case, sc, "suite: a train-split episode feeds the explicit brain")
        s = self.act(crec, ep, "solve_full")
        self._close(ep, crec, s.get("verified") is True, "ingest")
        time.sleep(2)
        after = self.stats()
        self.check(crec, "closing a train episode adds a case", after.get("cases", 0) > before.get("cases", 0),
                   [before.get("cases"), after.get("cases")])
        pb = lambda st: sum(x["n"] for x in st.get("playbook", []))  # noqa: E731
        crec["observations"] = {"cases": [before.get("cases"), after.get("cases")],
                                "playbook_entries": [pb(before), pb(after)]}

    def k_relabel(self, sc, case, crec):
        eps = self._suite_eps(case["of"])
        if not self.check(crec, "an episode to relabel exists", bool(eps), eps):
            return
        ep = eps[0]
        self.api.post(f"/episodes/{ep}/relabel", {"hindsight_goal": "suite: reached a verified two-stage layout"})
        self.api.post(f"/episodes/{ep}/split", {"split": "train"})
        mid = self.api.get(f"/episodes/{ep}")
        self.api.post(f"/episodes/{ep}/split", {"split": "test"})
        end = self.api.get(f"/episodes/{ep}")
        self.check(crec, "hindsight goal is stored", bool(end.get("hindsight_goal")), end.get("hindsight_goal"))
        self.check(crec, "split can be switched and switched back",
                   mid.get("split") == "train" and end.get("split") == "test", [mid.get("split"), end.get("split")])
        crec["episodes"] = [ep]

    def k_lint(self, sc, case, crec):
        r = self.api.post("/knowledge/lint")
        self.check(crec, "lint runs", "_error" not in r, r.get("detail"))
        crec["observations"] = {k: v for k, v in r.items() if not isinstance(v, (list, dict))} if isinstance(r, dict) else {}

    def k_export(self, sc, case, crec):
        r = self.api.post("/datasets/export", {"kind": case["kind"]})
        self.check(crec, f"{case['kind']} export succeeds", "_error" not in r, r.get("detail"))
        name = r.get("name") or ""
        conf = self.ctx.get("confidential") or {}
        path = Settings().exports_dir / name if name else None
        if path and path.is_file() and case["kind"] != "parquet" and conf:
            text = path.read_text(encoding="utf-8", errors="replace")
            self.check(crec, "confidential suite episode is not exported",
                       conf["episode"] not in text and conf["netlist"] not in text, name)
        crec["observations"] = {k: r.get(k) for k in ("name", "records", "tables") if k in r}

    def k_algebra(self, sc, case, crec):
        blocks = self.api.get("/algebra/blocks").get("blocks", [])
        spec = next((b["spec"] for b in blocks if b["id"] == case["spec_id"]), None)
        if not self.check(crec, "reference spec exists", spec is not None, case["spec_id"]):
            return
        ok = self.api.post("/algebra/validate", {"spec": spec})
        self.check(crec, "valid spec passes static validation", ok.get("ok") is True, ok.get("errors"))
        syn = self.api.post("/algebra/validate", {"spec": {**spec, "id": "suite_synonym_probe"}})
        self.check(crec, "a renamed copy is detected as a synonym", syn.get("duplicate_of") == case["spec_id"],
                   syn.get("duplicate_of"))
        bad = self.api.post("/algebra/validate", {"spec": {**spec, "statements": [{"assert": {"nonsense": 1}}]}})
        self.check(crec, "invalid spec is rejected with errors", bad.get("ok") is False and bool(bad.get("errors")),
                   bad.get("errors"))
        crec["observations"]["invalid_spec_errors"] = (bad.get("errors") or [])[:2]
        job = self.api.post("/algebra/prove", {"spec_id": case["spec_id"], "builtin_id": case["builtin_id"],
                                               "cells": case["cells"], "time_limit": self.defaults["time_limit"]})
        if not self.check(crec, "proof starts", "_error" not in job, job.get("detail")):
            return
        v = self.poll(f"/jobs/{job['id']}", limit=1200, every=10)
        summ = v.get("summary") or {}
        self.check(crec, "proof finishes", v.get("status") == "done", v.get("status"))
        crec["observations"]["proof"] = {"verdict": summ.get("verdict"),
                                         "cells": summ.get("cells")}
        prim = self.api.get("/algebra/primitives").get("primitives", [])
        crec["observations"]["primitive_queue"] = [(p["primitive"], p["implemented"], len(p["blocks_builtins"]),
                                                    p["requests"]) for p in prim]

    def k_explore(self, sc, case, crec):
        job = self.api.post("/explore", {"cells": case["cells"], "episodes": case["episodes"]})
        v = self.poll(f"/jobs/{job.get('id')}", limit=1200, every=10)
        self.check(crec, "exploration finishes", v.get("status") == "done", v.get("status"))
        crec["episodes"] = v.get("episodes", [])

    def k_train(self, sc, case, crec):
        r = self.api.post("/predictor/train")
        self.check(crec, "predictor trains", "_error" not in r, r.get("detail"))
        crec["observations"] = r if isinstance(r, dict) else {}

    def k_eval(self, sc, case, crec):
        job = self.api.post("/eval", {"variant": case["variant"], "max_steps": case["max_steps"]})
        v = self.poll(f"/jobs/{job.get('id')}", limit=1800, every=15)
        self.check(crec, "evaluation finishes", v.get("status") == "done", v.get("status"))
        crec["observations"] = v.get("summary") or {}


# ===================================================================== report
def _cell(case: dict) -> str:
    c = case.get("cell") or case.get("subckt") or case.get("query") or case.get("kind") or case.get("of") or "—"
    p = case.get("preset")
    return f"{c} ({p})" if p else c


def render(results: dict, catalog: dict, ui: dict | None) -> str:
    sc_cat = {s["id"]: s for s in catalog["scenarios"]}
    # Partial reruns append scenarios out of order; report them in catalog order.
    order = {sid: i for i, sid in enumerate(sc_cat)}
    results = {**results, "scenarios": dict(sorted(results["scenarios"].items(),
                                                   key=lambda kv: order.get(kv[0], len(order))))}
    L: list[str] = []
    out = L.append
    out(f"# 情境測試報告：run `{results['run_id']}`\n")
    out(f"開始 {results.get('started')}，結束 {results.get('finished', '（未完成）')}。"
        f"引擎 {((results.get('versions') or {}).get('engine'))}，模型 {(results.get('llm') or {}).get('model')}。\n")
    out("由 `python -m cellgen_platform.suite run` 透過 HTTP API 自動執行；UI 部分由 subagent 用瀏覽器操作。"
        "情境定義在 `services/platform/scenarios/catalog.json`，原始結果在 `data/platform/suite-runs/"
        f"{results['run_id']}/results.json`。\n")

    # ---- summary
    tot_c = tot_p = 0
    rows = []
    for sid, rec in results["scenarios"].items():
        checks = [c for case in rec.get("cases", []) for c in case["checks"]]
        p = sum(c["pass"] for c in checks)
        tot_c += len(checks)
        tot_p += p
        state = "略過" if rec.get("skipped") else ("通過" if p == len(checks) else f"**{len(checks) - p} 項未過**")
        rows.append(f"| {sid} | {rec['title']} | {', '.join(rec['maps'])} | {len(rec.get('cases', []))} | "
                    f"{p}/{len(checks)} | {state} |")
    out("## 1. 總覽\n")
    out(f"自動化檢查 **{tot_p}/{tot_c}** 通過。\n")
    out("| 情境 | 內容 | 對應分析情境 | case 數 | 檢查 | 結果 |\n|---|---|---|---|---|---|")
    L.extend(rows)
    out("")

    # ---- coverage
    out("## 2. 覆蓋率\n")
    out("### 2.1 系統分析的 19 個情境（S1–S19）\n")
    out("| 情境 | 內容 | API 自動化 | 瀏覽器 UI | 備註 |\n|---|---|---|---|---|")
    ui_pages = {}
    if ui:
        for u in ui.get("scenarios", []):
            ui_pages[u["id"]] = u.get("result")
    ui_map = {"S5": ["U08"], "S6": ["U09"], "S7": ["U02", "U03", "U04"], "S8": ["U05"], "S12": [], "S14": ["U07"],
              "S16": ["U11"], "S18": ["U11"], "S19": ["U06"], "S1": ["U10"], "S2": ["U10"], "S3": ["U07"]}
    covered = 0
    for s, title in catalog["analysis_scenarios"].items():
        api_ids = [sid for sid, rec in results["scenarios"].items() if s in rec["maps"] and not rec.get("skipped")]
        uis = [f"{u}:{ui_pages[u]}" for u in ui_map.get(s, []) if u in ui_pages]
        note = catalog.get("not_automated", {}).get(s, "")
        if api_ids or uis:
            covered += 1
        out(f"| {s} | {title} | {', '.join(api_ids) or '—'} | {', '.join(uis) or '—'} | {note} |")
    out(f"\n19 個情境中 **{covered}** 個至少有一項測試。\n")

    actions_all = [a for a in ["load_cell", "solve_full", "solve_placement_only", "route_with_placement",
                               "resolve_window", "set_hint", "fix_instances", "unfix_instances", "enable_mirror",
                               "enable_dummy_slots", "set_objective_weights", "set_solver_option", "relax_rule",
                               "restore_rule", "add_block", "compose_block", "remove_block", "finish",
                               "query_state", "query_knowledge", "run_verifier", "predict_effects"]]
    used: dict[str, int] = {}
    for rec in results["scenarios"].values():
        for case in rec.get("cases", []):
            for st in case["steps"]:
                used[st["action"]] = used.get(st["action"], 0) + 1
            for s in (case.get("observations") or {}).get("steps", []) if isinstance(case.get("observations"), dict) else []:
                used[s["action"]] = used.get(s["action"], 0) + 1
    out("### 2.2 Action 覆蓋（22 個）\n")
    hit = [a for a in actions_all if a in used]
    out(f"用到 **{len(hit)}/22**：" + "、".join(f"`{a}`×{used[a]}" for a in hit) + "\n")
    miss = [a for a in actions_all if a not in used]
    out("沒用到：" + ("、".join(f"`{a}`" for a in miss) if miss else "無") + "\n")

    out("### 2.3 Cell × 製程\n")
    grid: dict[tuple, list[str]] = {}
    for sid, rec in results["scenarios"].items():
        for case in rec.get("cases", []):
            c = case["case"]
            if c.get("cell"):
                grid.setdefault((c["cell"], c.get("preset", catalog["defaults"]["preset"])), []).append(sid)
            if rec.get("kind") == "m0_cut":
                grid.setdefault((c["cell"], sc_cat[sid]["cut_preset"]), []).append(sid)
    presets = sorted({p for _, p in grid})
    cells = sorted({c for c, _ in grid})
    out("| cell | " + " | ".join(presets) + " |\n|---|" + "---|" * len(presets))
    for c in cells:
        out(f"| {c} | " + " | ".join(", ".join(sorted(set(grid.get((c, p), [])))) or "·" for p in presets) + " |")
    out("")

    # ---- results per scenario
    out("## 3. 各情境結果\n")
    for sid, rec in results["scenarios"].items():
        out(f"### {sid} {rec['title']}\n")
        if rec.get("skipped"):
            out(f"略過：{rec['skipped']}\n")
            continue
        if sc_cat.get(sid, {}).get("note"):
            out(sc_cat[sid]["note"] + "\n")
        kind = rec.get("kind")
        if kind == "baseline":
            out("| cell | 製程 | 狀態 | score | via | 寬度 | 求解秒數 | 驗證 |\n|---|---|---|---|---|---|---|---|")
            for case in rec["cases"]:
                o = case["observations"]
                s = next((x for x in case["steps"] if x["action"] == "solve_full"), {})
                out(f"| {case['case']['cell']} | {case['case'].get('preset', catalog['defaults']['preset'])} | "
                    f"{o.get('status')} | {o.get('score')} | {o.get('via')} | {o.get('width')} | "
                    f"{_r(o.get('walltime'))} | {_v(s.get('verified'))} |")
        elif kind == "two_stage":
            out("| cell | 擺放秒數 | 繞線結果 | 救援 | 最終 score | 一次全解 score |\n|---|---|---|---|---|---|")
            for case in rec["cases"]:
                o = case["observations"]
                out(f"| {case['case']['cell']} | {_r(o.get('placement_seconds'))} | {o.get('route_status')} "
                    f"{o.get('route_score') or ''} | {o.get('recovered_by', '不需要')} | {o.get('final_score')} | "
                    f"{o.get('baseline_score', '—')} |")
        elif kind == "m0_cut":
            out("| cell | 4 軌參考 | " + " | ".join(r["rung"] for r in sc_cat[sid]["ladder"]) + " | 救回 |")
            out("|---|---|" + "---|" * len(sc_cat[sid]["ladder"]) + "---|")
            for case in rec["cases"]:
                o = case["observations"]
                ref = o.get("reference_4T", {})
                cells_ = []
                by = {r["rung"]: r for r in o.get("ladder", [])}
                for rung in sc_cat[sid]["ladder"]:
                    r = by.get(rung["rung"])
                    if not r:
                        cells_.append("·")
                    else:
                        tag = "✓" if r["verified"] else ("✗ " + ",".join(r.get("failing") or []) if r["status"] in SOLVED else "")
                        cells_.append(f"{r['status']} {r['score'] or ''} {tag}".strip())
                out(f"| {case['case']['cell']} | {ref.get('status')} {ref.get('score') or ''} | " + " | ".join(cells_)
                    + f" | {o.get('rescued_by') or '**沒救回**'} |")
            out("\n救援階梯是累加的：後一階保留前面所有設定（例如 dummy 開了就一直開著）。✓＝驗證通過，✗＝解出來但驗證未過（列出未過的檢查）。")
        elif kind == "m0_probe":
            out("| cell | 救法 | 狀態 | score | 寬度 | via | 驗證 |\n|---|---|---|---|---|---|---|")
            for case in rec["cases"]:
                for r in case["observations"].get("probes", []):
                    tag = "✓" if r["verified"] else ("✗ " + ",".join(r.get("failing") or []) if r["status"] in SOLVED else "—")
                    out(f"| {case['case']['cell']} | {r['probe']} | {r['status']} | {r['score'] or '—'} | "
                        f"{r['width'] or '—'} | {r['via'] or '—'} | {tag} |")
        elif kind in ("agent", "scripted"):
            for case in rec["cases"]:
                o = case["observations"]
                out(f"**{_cell(case['case'])}**：run {o.get('run')}，{o.get('status')}，episode {o.get('episode_status')}，"
                    f"最佳驗證 score {o.get('best_verified_score')}")
                seq = " → ".join(f"{s['action']}" + (f"({s['status']}{' ✓' if s['verified'] else ''})" if s['status'] else "")
                                 for s in o.get("steps", []))
                out(f"\n步驟：{seq}\n")
        else:
            for case in rec["cases"]:
                o = case.get("observations")
                if o:
                    out(f"- {_cell(case['case'])}：`{json.dumps(o, ensure_ascii=False)[:600]}`")
        fails = [(case["case"], c) for case in rec["cases"] for c in case["checks"] if not c["pass"]]
        if fails:
            out("\n未通過的檢查：\n")
            for case, c in fails:
                out(f"- {_cell(case)}：{c['name']}（實際：`{json.dumps(c.get('actual'), ensure_ascii=False)[:300]}`）")
        eps = sorted({e for case in rec["cases"] for e in case.get("episodes", [])})
        out(f"\nepisodes：{', '.join(f'`{e}`' for e in eps) or '—'}\n")

    # ---- UI
    out("## 4. 瀏覽器 UI 測試\n")
    if not ui:
        out("沒有 ui-results.json。\n")
    else:
        out(f"測試者：{ui.get('tester')}；視窗：{ui.get('viewport')}。\n")
        out("| 情境 | 內容 | 結果 | 觀察 |\n|---|---|---|---|")
        titles = {u["id"]: u["title"] for u in catalog["ui_scenarios"]}
        for u in ui.get("scenarios", []):
            out(f"| {u['id']} | {titles.get(u['id'], '')} | {u.get('result')} | "
                f"{(u.get('observed') or '').replace('|', '／').replace(chr(10), ' ')[:220]} |")
        issues = [(u["id"], "指南", i) for u in ui.get("scenarios", []) for i in u.get("guide_issues", [])] + \
                 [(u["id"], "介面", i) for u in ui.get("scenarios", []) for i in u.get("ui_issues", [])]
        order = {"blocker": 0, "confusing": 1, "minor": 2}
        issues.sort(key=lambda x: order.get(x[2].get("severity"), 3))
        if issues:
            out("\n問題清單（依嚴重度）：\n")
            out("| 情境 | 類別 | 嚴重度 | 問題 |\n|---|---|---|---|")
            for sid, cat, i in issues:
                out(f"| {sid} | {cat}{(' ' + i['section']) if i.get('section') else ''} | {i.get('severity')} | "
                    f"{i.get('issue', '').replace('|', '／').replace(chr(10), ' ')} |")
        out(f"\nUI 測試建立的 episodes：{', '.join(f'`{e}`' for e in ui.get('episodes_created', [])) or '—'}\n")

    out("## 5. 怎麼重跑與擴充\n")
    out("```powershell\n.venv\\Scripts\\python.exe -X utf8 -m cellgen_platform.suite run --run-id <新的 id>\n```\n")
    out("* 只跑部分：`--only SC03,SC10`；含探索、訓練、評估：`--full`。\n"
        "* 加 cell 或參數：在 `catalog.json` 對應情境的 `cases` 加一筆；加新種類：在 `suite.py` 寫一個 `k_<kind>`。\n"
        "* 重新產生報告（例如 UI 結果後來才補上）：`python -m cellgen_platform.suite report --run-id <id>`。\n"
        "* 這次 run 的 episode 都帶 `suite:<run_id>` 標籤，預設在測試集，不會進 playbook、案例與訓練資料。\n")
    return "\n".join(L) + "\n"


def _r(x):
    return f"{x:.1f}" if isinstance(x, (int, float)) else (x if x is not None else "—")


def _v(x):
    return "通過" if x is True else ("未過" if x is False else "—")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cellgen_platform.suite")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "report"):
        p = sub.add_parser(name)
        p.add_argument("--run-id", required=True)
        p.add_argument("--api", default="http://localhost:8000/api/platform")
        p.add_argument("--catalog", default=str(CATALOG))
        if name == "run":
            p.add_argument("--only", default="")
            p.add_argument("--full", action="store_true")
    a = ap.parse_args(argv)
    catalog = json.loads(Path(a.catalog).read_text(encoding="utf-8"))
    out_dir = Settings().data_dir / "suite-runs" / a.run_id
    if a.cmd == "run":
        Run(Api(a.api), a.run_id, out_dir, catalog).run({s for s in a.only.split(",") if s} or None, a.full)
    results = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    ui_path = out_dir / "ui-results.json"
    ui = json.loads(ui_path.read_text(encoding="utf-8")) if ui_path.is_file() else None
    (out_dir / "report.md").write_text(render(results, catalog, ui), encoding="utf-8")
    print(out_dir / "report.md")


if __name__ == "__main__":
    main()
