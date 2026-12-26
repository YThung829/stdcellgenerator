"""ActionService: the one door every operator walks through.

Web UI buttons, MCP tool calls (cloud teacher), the local agent and the
auto-explorer all end up in ``ActionService.execute``. There is no other
write path, which is what makes the platform a data collector: every step is
an append-only event with the operator's identity, the action's version, the
parameters, the model config it produced, and -- for solving actions -- the
solver result, the verifier verdict and the delta against the previous best.

State is never stored; it is folded from events (``state``). Replay re-runs
the action events of an episode and compares metrics step by step.
"""

from __future__ import annotations

import re

import hashlib
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import ValidationError

from cellgen_platform.score import architecture, score as score_solve
from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform import verifier as V
from cellgen_platform.blocks import BlockLibrary
from cellgen_platform.db import Database, dumps, loads, now
from cellgen_platform.modelconfig import ModelConfig, loosened_rules, parse_option_value
from cellgen_platform.runner import SolverRunner

OPERATORS = ("human", "cloud_model", "local_model", "auto_explore", "replay", "script")
MODELS = ("cloud_model", "local_model")
SOLVED = {"OPTIMAL", "FEASIBLE"}


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class ActionService:
    def __init__(self, db: Database, runner: SolverRunner, blocks: BlockLibrary, *,
                 engine_src: Path, netlist_dir: Path, versions: dict,
                 defaults: dict | None = None, drc_deck: str = ""):
        self.db = db
        self.runner = runner
        self.blocks = blocks
        self.engine_src = engine_src
        self.netlist_dir = netlist_dir
        self.versions = versions
        self.defaults = defaults or {}
        self.drc_deck = drc_deck
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        # Hooks: called with the episode id when an episode closes (ingest),
        # and to answer the read-only queries that need the brains.
        self.on_finish: list[Callable[[str], None]] = []
        self.knowledge_query: Callable[[str, int, dict], dict] | None = None
        self.compose_block: Callable[[dict, str | None, str, str], dict] | None = None
        self.effect_predictor: Callable[[dict, dict], list[dict]] | None = None
        self.progress: dict[str, str] = {}

    # ------------------------------------------------------------ episodes
    def create_episode(self, *, task: str = "", operator: str = "human", goal: str = "",
                       config: dict | None = None, split: str = "train",
                       confidential: bool = False, parent_id: str | None = None,
                       tags: list[str] | None = None) -> dict:
        self._check_operator(operator)
        base = {"time_limit": self.defaults.get("time_limit", 60), "seed": self.defaults.get("seed", 32)}
        try:
            cfg = ModelConfig(**{**base, **(config or {})})
        except ValidationError as exc:
            raise ServiceError(f"invalid config: {exc}") from exc
        if cfg.netlist_id and not self.netlist_exists(cfg.netlist_id):
            raise ServiceError(f"unknown netlist {cfg.netlist_id}")
        if operator == "cloud_model" and confidential:
            raise ServiceError("cloud models may not open episodes on confidential designs", 403)
        if operator == "cloud_model" and cfg.netlist_id and self.netlist_meta(cfg.netlist_id).get("confidential"):
            raise ServiceError("this netlist is confidential: not available to cloud models", 403)
        eid = f"ep_{uuid.uuid4().hex[:10]}"
        self.db.execute(
            "INSERT INTO episodes (id, created_at, operator, task, goal, split, confidential,"
            " initial_config, versions, parent_id, tags) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (eid, now(), operator, task, goal, split, int(confidential),
             cfg.model_dump_json(), dumps({**self.versions, "actions": self.action_versions()}),
             parent_id, dumps(tags or [])))
        return self.episode(eid)

    def episode(self, episode_id: str, *, full: bool = False, operator: str | None = None) -> dict:
        ep = self.db.one("SELECT * FROM episodes WHERE id=?", (episode_id,))
        if ep is None:
            raise ServiceError(f"no episode {episode_id}", 404)
        ep = _decode_episode(ep)
        self._check_access(ep, operator)
        if full:
            ep["events"] = self.events(episode_id)
            ep["messages"] = self.messages(episode_id)
            ep["state"] = self.state(episode_id)
        return ep

    def list_episodes(self, limit: int = 200, status: str | None = None,
                      operator: str | None = None) -> list[dict]:
        sql = "SELECT e.*, (SELECT COUNT(*) FROM events v WHERE v.episode_id=e.id) AS steps," \
              " (SELECT COALESCE(MIN(CASE WHEN json_extract(r.verifier,'$.pass')=1 THEN r.objective END)," \
              "  MIN(CASE WHEN json_extract(r.delta,'$.unrouted') IS NULL THEN r.objective END))" \
              "  FROM results r WHERE r.episode_id=e.id AND r.status IN ('OPTIMAL','FEASIBLE')) AS best_objective" \
              " FROM episodes e"
        cond, args = [], []
        if status:
            cond.append("e.status=?")
            args.append(status)
        if operator:
            cond.append("e.operator=?")
            args.append(operator)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY e.created_at DESC LIMIT ?"
        args.append(limit)
        return [_decode_episode(r) for r in self.db.query(sql, args)]

    def events(self, episode_id: str) -> list[dict]:
        rows = self.db.query(
            "SELECT v.*, r.status AS r_status, r.objective, r.walltime, r.metrics, r.delta,"
            " r.verifier, r.artifacts FROM events v LEFT JOIN results r ON r.event_id=v.id"
            " WHERE v.episode_id=? ORDER BY v.seq", (episode_id,))
        out = []
        for r in rows:
            ev = {k: r[k] for k in ("id", "seq", "ts", "operator", "kind", "action", "action_version", "note")}
            ev["params"] = loads(r["params"], {})
            ev["config_after"] = loads(r["config_after"])
            if r["r_status"] is not None:
                ev["result"] = {"status": r["r_status"], "objective": r["objective"],
                                "walltime": r["walltime"], "metrics": loads(r["metrics"], {}),
                                "delta": loads(r["delta"], {}), "verifier": loads(r["verifier"], {}),
                                "artifacts": loads(r["artifacts"], {})}
            out.append(ev)
        return out

    def messages(self, episode_id: str, operator: str | None = None) -> list[dict]:
        if operator is not None:
            self.episode(episode_id, operator=operator)
        rows = self.db.query("SELECT * FROM messages WHERE episode_id=? ORDER BY seq", (episode_id,))
        for r in rows:
            r["tool_calls"] = loads(r["tool_calls"])
        return rows

    # --------------------------------------------------------------- state
    def state(self, episode_id: str, operator: str | None = None) -> dict:
        """Fold the events: the current config and the latest solution."""
        ep = self.db.one("SELECT initial_config, confidential FROM episodes WHERE id=?", (episode_id,))
        if ep is None:
            raise ServiceError(f"no episode {episode_id}", 404)
        self._check_access(ep, operator)
        cfg = loads(ep["initial_config"])
        row = self.db.one("SELECT config_after FROM events WHERE episode_id=? AND config_after IS NOT NULL"
                          " ORDER BY seq DESC LIMIT 1", (episode_id,))
        if row:
            cfg = loads(row["config_after"])
        last = self._last_solve(episode_id)
        best = self._best_solve(episode_id)
        netlist = self._netlist_stats(cfg)
        result_view = None
        if last:
            result_view = {**last, "layout_metrics": (last.get("layout") or {}).get("metrics")}
        vector, named = F.featurize(cfg, result_view, netlist)
        return {
            "config": cfg, "last_result": _strip_layout(last), "best_result": _strip_layout(best),
            "layout": (last or {}).get("layout"), "netlist": netlist,
            "summary": F.summarize(cfg, result_view, netlist),
            "features": named, "vector": vector, "feature_version": F.VERSION,
        }

    def _netlist_stats(self, cfg: dict) -> dict:
        path = self._cdl_path(cfg)
        return F.netlist_stats(str(path), cfg.get("cell", "")) if path else {}

    def _cdl_path(self, cfg: dict) -> Path | None:
        if cfg.get("netlist_id"):
            return self.netlist_dir / f"{cfg['netlist_id']}.cdl"
        try:
            import importlib
            run = importlib.import_module("src.cellgen.run")
            return run.resolve_preset(cfg.get("preset", ""), repo_root=self.engine_src).cdl_file
        except Exception:
            return self.engine_src / "input" / "cdl" / "PROBE_2F4T.cdl"

    def _solve_rows(self, episode_id: str, order: str, solved_only: bool) -> dict | None:
        cond = " AND r.status IN ('OPTIMAL','FEASIBLE')" if solved_only else " AND r.status != 'QUERY'"
        row = self.db.one(
            "SELECT r.*, v.seq, v.action FROM results r JOIN events v ON v.id=r.event_id"
            f" WHERE r.episode_id=?{cond} ORDER BY {order} LIMIT 1", (episode_id,))
        if not row:
            return None
        return {"event_id": row["event_id"], "seq": row["seq"], "action": row["action"],
                "status": row["status"], "objective": row["objective"], "walltime": row["walltime"],
                "metrics": loads(row["metrics"], {}), "delta": loads(row["delta"], {}),
                "verifier": loads(row["verifier"], {}), "artifacts": loads(row["artifacts"], {}),
                "layout": loads(row["layout"])}

    def _last_solve(self, episode_id):
        return self._solve_rows(episode_id, "v.seq DESC", solved_only=False)

    def _last_solved(self, episode_id):
        return self._solve_rows(episode_id, "v.seq DESC", solved_only=True)

    def _reference(self, episode_id, previous: dict | None, passed: bool | None) -> dict | None:
        """The layout a new solve is compared with: the latest solved one. A layout that passed is
        not compared with one that did not (a placement without wires always scores lower) while
        the episode holds a verified one."""
        if passed and previous is not None and (previous.get("verifier") or {}).get("pass") is False:
            return self._solve_rows(episode_id, "COALESCE(json_extract(r.verifier, '$.pass'), 0) DESC, v.seq DESC",
                                    solved_only=True)
        return previous

    def _best_solve(self, episode_id):
        # Verified layouts first, then by score. SQLite sorts NULL first under
        # ASC, and a placement-only solve has no score: without the NULL guard
        # the unrouted placement became "best" and a verified episode closed
        # as unverified.
        return self._solve_rows(
            episode_id,
            "COALESCE(json_extract(r.verifier, '$.pass'), 0) DESC, r.objective IS NULL, r.objective ASC",
            solved_only=True)

    # ------------------------------------------------------------- execute
    def execute(self, episode_id: str, action: str, params: dict | None = None,
                operator: str = "human", note: str = "") -> dict:
        self._check_operator(operator)
        ep = self.episode(episode_id, operator=operator)
        if ep["status"] != "open":
            raise ServiceError(f"episode {episode_id} is {ep['status']}; open a new one", 409)
        try:
            adef = A.get(action)
        except A.ActionError as exc:
            raise ServiceError(str(exc)) from exc
        try:
            parsed = adef.params(**(params or {}))
        except ValidationError as exc:
            raise ServiceError(f"invalid parameters for {action}: {exc.errors(include_url=False)}") from exc

        with self._episode_lock(episode_id):
            if adef.readonly:
                return self._query(ep, adef, parsed, operator, note)
            st = self.state(episode_id)
            cfg = ModelConfig(**st["config"])
            last = self._last_solved(episode_id)
            ctx = A.Context(
                last_res=_path(last, "res"), last_var=_path(last, "var"),
                last_layout=(last or {}).get("layout"),
                resolve_block=self.blocks.resolve, resolve_netlist=self.netlist_exists,
                compose_block=(None if self.compose_block is None else
                               lambda spec, replaces: self.compose_block(spec, replaces, operator, episode_id)))
            try:
                new_cfg = adef.apply(cfg, parsed, ctx)
            except A.ActionError as exc:
                # A failed precondition is still data: the agent tried it here.
                self._append_event(episode_id, operator, "rejected", adef, parsed, None, str(exc))
                raise ServiceError(str(exc), 422) from exc
            # The episode's compute budget holds whatever an action asked for.
            cap, capped = cfg.time_cap, None
            if cap and new_cfg.time_limit > cap:
                capped = f"time_limit held at the episode's cap of {cap}s"
            if cap and (new_cfg.time_cap != cap or new_cfg.time_limit > cap):
                new_cfg = new_cfg.model_copy(update={"time_cap": cap,
                                                     "time_limit": min(new_cfg.time_limit, cap)})

            event_id, seq = self._append_event(episode_id, operator, "action", adef, parsed,
                                               new_cfg.model_dump(), note)
            result = None
            if adef.solves:
                result = self._solve_and_record(episode_id, event_id, new_cfg, last)
            if action == "finish":
                self._close(episode_id, *self._finish_outcome(episode_id, parsed.outcome, parsed.summary, operator))
        out = {"event_id": event_id, "seq": seq, "action": action, "version": adef.version,
               "config": new_cfg.model_dump(), "result": result}
        if capped:
            out["notice"] = capped
        if action == "finish":
            self._fire_finish(episode_id)
        return out

    def _solve_and_record(self, episode_id: str, event_id: int, cfg: ModelConfig,
                          previous: dict | None, outcome=None) -> dict:
        # `outcome` given: a solve that already ran elsewhere (record_external).
        self.progress[episode_id] = f"solving {cfg.cell} (limit {cfg.time_limit}s)"
        try:
            outcome = outcome if outcome is not None else self.runner.solve(cfg)
        except Exception as exc:
            # A crash is an outcome too: record it so the step is not left
            # without a result (and so the failure is training data).
            logger.exception(f"[{episode_id}] solve crashed")
            from cellgen_platform.runner import SolveOutcome
            outcome = SolveOutcome(run_id="", status="ERROR", ok=False, objective=None, walltime=None,
                                   error=f"{type(exc).__name__}: {exc}")
        finally:
            self.progress.pop(episode_id, None)
        layout = outcome.layout
        verdict = V.verify(outcome.status, layout, outcome.artifacts, self.drc_deck,
                           unreplaced_rules=self._unreplaced_rules(cfg), routed=cfg.enable_routing,
                           family=architecture(cfg.preset))
        metrics = {**outcome.metrics, **((layout or {}).get("metrics") or {})}
        metrics.pop("congestion", None)
        # Judge by the score (reference edge costs), not the solver's own
        # objective: cost weights are knobs, and a knob must not grade itself.
        sc = score_solve(cfg.preset, cfg.overrides, outcome.objective, outcome.artifacts.get("var"))
        metrics["solver_objective"] = outcome.objective
        metrics["score_exact"] = sc["exact"]
        objective = sc["score"] if outcome.status in SOLVED else None
        # Compared with the last solved layout; with none yet, with the last attempt,
        # so a step that turns INFEASIBLE into a layout counts (it used to read as a baseline).
        passed = verdict.get("pass")
        delta = _delta(self._reference(episode_id, previous, passed), outcome.status, objective, metrics,
                       None if previous is not None else self._last_solve(episode_id),
                       passed=passed, routed=cfg.enable_routing)
        self.db.execute(
            "INSERT INTO results (event_id, episode_id, status, objective, walltime, metrics, delta,"
            " verifier, artifacts, layout) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (event_id, episode_id, outcome.status, objective, outcome.walltime, dumps(metrics),
             dumps(delta), dumps(verdict), dumps({**outcome.artifacts, "run_id": outcome.run_id}),
             dumps(layout) if layout else None))
        for gap in verdict.get("model_gaps", []) if cfg.enable_routing else []:   # no wires yet is no gap
            self.db.execute("INSERT INTO model_gaps (ts, episode_id, event_id, kind, detail) VALUES (?,?,?,?,?)",
                            (now(), episode_id, event_id, gap["kind"], gap["detail"]))
        self._record_features(episode_id, event_id)
        return {"status": outcome.status, "objective": objective, "solver_objective": outcome.objective,
                "walltime": outcome.walltime,
                "metrics": metrics, "delta": delta, "verifier": verdict, "run_id": outcome.run_id,
                "error": _short_error(outcome.status, outcome.error, cfg)}

    def process_options(self, preset: str) -> dict:
        """The engine settings a process (preset) fixes through its CONFIG_OVERRIDES."""
        try:
            from src.cellgen import run
            pairs = run.resolve_preset(preset, repo_root=self.engine_src).overrides
        except Exception:
            return {}
        out = {}
        for pair in pairs:
            key, _, value = pair.partition("=")
            out[key] = parse_option_value(value)
        return out

    def _unreplaced_rules(self, cfg: ModelConfig) -> list[str]:
        """Relaxed built-ins not stood in for by a mounted block proven equivalent to them.

        A rule counts as relaxed whether it was switched off with relax_rule or
        by loosening the solver option that guards it (set_solver_option).
        """
        relaxed = sorted(set(cfg.disabled_builtins)
                         | set(loosened_rules(cfg.overrides, self.process_options(cfg.preset))))
        if not relaxed:
            return []
        covered = set()
        algebra = getattr(self.blocks, "algebra", None)
        if algebra is not None:
            for b in cfg.blocks:
                proof = algebra.latest_proof(b.id)
                if proof and proof["verdict"] == "equivalent":
                    covered.add(proof["builtin_id"])
        return [r for r in relaxed if r not in covered]

    def _record_features(self, episode_id: str, event_id: int) -> None:
        st = self.state(episode_id)
        self.db.execute("INSERT OR REPLACE INTO features (event_id, episode_id, vector, summary, version)"
                        " VALUES (?,?,?,?,?)",
                        (event_id, episode_id, dumps(st["vector"]), st["summary"], F.VERSION))

    def _query(self, ep: dict, adef: A.ActionDef, parsed, operator: str, note: str) -> dict:
        eid = ep["id"]
        if adef.name == "query_state":
            st = self.state(eid)
            response = {k: st[k] for k in ("config", "last_result", "best_result", "summary", "netlist")}
            if st["layout"]:
                response["placement"] = st["layout"]["placement"]
        elif adef.name == "query_knowledge":
            if self.knowledge_query is None:
                response = {"hits": [], "note": "explicit brain not loaded"}
            else:
                st = self.state(eid)
                # The operator decides the data class it may see (nothing confidential to the cloud).
                response = self.knowledge_query(parsed.query, parsed.limit, st, operator=operator, episode_id=eid)
        elif adef.name == "run_verifier":
            last = self._last_solve(eid)
            response = {"verifier": None, "note": "nothing solved yet"} if not last else {
                "verifier": V.verify(last["status"], last.get("layout"), last["artifacts"], self.drc_deck,
                                     unreplaced_rules=last["verifier"].get("checks", {}).get("rules_intact", {}).get("relaxed"),
                                     routed=last["action"] != "solve_placement_only",
                                     family=architecture(self.state(eid)["config"]["preset"]))}
        elif adef.name == "predict_effects":
            st = self.state(eid)
            if self.effect_predictor is None:
                response = {"ranking": [], "note": "predictor not trained yet"}
            else:
                ranking = self.effect_predictor(st, {})
                # Which predictor version answered (None: empirical means or the rule).
                response = {"ranking": ranking, "version": next(
                    (r.get("version") for r in ranking if r.get("version") is not None), None)}
        else:  # pragma: no cover
            raise ServiceError(f"unhandled query {adef.name}")
        event_id, seq = self._append_event(eid, operator, "query", adef, parsed, None, note)
        self.db.execute("INSERT INTO results (event_id, episode_id, status, metrics) VALUES (?,?,?,?)",
                        (event_id, eid, "QUERY", dumps(_truncate(response))))
        return {"event_id": event_id, "seq": seq, "action": adef.name, "version": adef.version,
                "response": response}

    def _append_event(self, episode_id: str, operator: str, kind: str, adef: A.ActionDef | None,
                      parsed, config_after: dict | None, note: str = "") -> tuple[int, int]:
        with self.db.transaction() as db:
            seq = db.one("SELECT COALESCE(MAX(seq), 0) + 1 AS s FROM events WHERE episode_id=?",
                         (episode_id,))["s"]
            cur = db.execute(
                "INSERT INTO events (episode_id, seq, ts, operator, kind, action, action_version, params,"
                " config_after, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (episode_id, seq, now(), operator, kind, adef.name if adef else None,
                 adef.version if adef else None,
                 parsed.model_dump_json() if hasattr(parsed, "model_dump_json") else dumps(parsed or {}),
                 dumps(config_after) if config_after is not None else None, note))
            return cur.lastrowid, seq

    # ------------------------------------------------------ human signals
    def override(self, episode_id: str, rejected: dict, chosen: dict | None,
                 operator: str = "human", note: str = "") -> dict:
        """A human rejects what an agent proposed (and optionally does something else).

        The most valuable data the platform collects: a (rejected, chosen)
        pair from an expert, which becomes a DPO preference pair.
        """
        self._check_operator(operator)
        ep = self.episode(episode_id, operator=operator)
        self._append_event(episode_id, operator, "override", None,
                           {"rejected": rejected, "chosen": chosen}, None, note)
        # On a closed episode (the agent already finished) the judgement is
        # still worth keeping as a preference pair; there is just nothing left
        # to execute the alternative on.
        if chosen and ep["status"] == "open":
            return self.execute(episode_id, chosen["action"], chosen.get("params") or {}, operator,
                                note=f"override: {note}")
        return {"overridden": True, "executed": False}

    def note(self, episode_id: str, text: str, operator: str = "human") -> dict:
        self.episode(episode_id, operator=operator)
        eid, seq = self._append_event(episode_id, operator, "note", None, {}, None, text)
        return {"event_id": eid, "seq": seq}

    def take_over(self, episode_id: str, operator: str = "human") -> dict:
        ep = self.episode(episode_id, operator=operator)
        if ep["status"] != "open":
            raise ServiceError("episode is closed")
        if "taken_over" not in (ep.get("tags") or []):
            self.db.execute("UPDATE episodes SET tags=json_insert(tags, '$[#]', 'taken_over') WHERE id=?",
                            (episode_id,))
        return self.note(episode_id, "human took over from the agent", operator)

    def record_message(self, episode_id: str, role: str, content: str = "", *,
                       tool_calls: list | None = None, tool_call_id: str | None = None,
                       name: str | None = None, model: str | None = None) -> None:
        with self.db.transaction() as db:
            seq = db.one("SELECT COALESCE(MAX(seq), 0) + 1 AS s FROM messages WHERE episode_id=?",
                         (episode_id,))["s"]
            db.execute("INSERT INTO messages (episode_id, seq, ts, role, content, tool_calls, tool_call_id,"
                       " name, model) VALUES (?,?,?,?,?,?,?,?,?)",
                       (episode_id, seq, now(), role, content or "",
                        dumps(tool_calls) if tool_calls else None, tool_call_id, name, model))

    def close(self, episode_id: str, outcome: str, summary: str = "", operator: str = "human") -> dict:
        """Close without going through the `finish` action (UI 'abandon', agent step limit)."""
        ep = self.episode(episode_id, operator=operator)
        if ep["status"] == "open":
            self._append_event(episode_id, operator, "verdict", None, {"outcome": outcome}, None, summary)
            self._close(episode_id, outcome, summary)
            self._fire_finish(episode_id)
        return self.episode(episode_id)

    def close_with_best(self, episode_id: str, reason: str, operator: str = "human") -> dict:
        """Close an episode that ends early (stop button, step limit, cancel).

        A verified layout found on the way is still its result, so it closes as a
        success with that layout instead of throwing the work away.
        """
        best = self._best_solve(episode_id)
        if best and best["verifier"].get("pass"):
            return self.close(episode_id, "success", f"{reason}; best verified objective {best['objective']}"
                              f" (step {best['seq']})", operator)
        return self.close(episode_id, "abandoned", f"{reason}, nothing verified", operator)

    def _finish_outcome(self, episode_id: str, outcome: str, summary: str, operator: str) -> tuple[str, str]:
        """The verifier decides both ways: a model that finishes as abandoned with a verified
        layout in hand (it kept trying for a better one, then gave up) still delivered it.
        A person's own 放棄 stands."""
        if outcome != "abandoned" or operator not in MODELS:
            return outcome, summary
        best = self._best_solve(episode_id)
        if not (best and best["verifier"].get("pass")):
            return outcome, summary
        return "success", (f"{summary} [finished as abandoned, but step {best['seq']} is verified: "
                           f"objective {best['objective']}]").strip()

    # ------------------------------------------------- a recorded layout, reused
    def layout_at(self, episode_id: str, seq: int) -> dict | None:
        """The latest solved layout of an episode at or before step ``seq`` whose files still exist."""
        row = self.db.one(
            "SELECT r.*, v.seq, v.action, v.config_after FROM results r JOIN events v ON v.id=r.event_id"
            " WHERE r.episode_id=? AND v.seq<=? AND r.status IN ('OPTIMAL','FEASIBLE') ORDER BY v.seq DESC LIMIT 1",
            (episode_id, int(seq)))
        if row is None:
            return None
        arts = loads(row["artifacts"], {}) or {}
        layout = loads(row["layout"])
        if not layout or not arts.get("res") or not Path(arts["res"]).is_file():
            return None
        return {"episode_id": episode_id, "seq": row["seq"], "action": row["action"], "status": row["status"],
                "objective": row["objective"], "walltime": row["walltime"], "metrics": loads(row["metrics"], {}) or {}, "artifacts": arts,
                "layout": layout, "config": loads(row["config_after"], {}) or {}}

    def seed_layout(self, episode_id: str, seed: dict, operator: str = "script") -> dict:
        """Start an episode from a layout recorded elsewhere (``layout_at``), without solving again.

        The engine does not reproduce geometry, so solving again would give another
        placement than the one an action was used on. The episode's own config stays.
        """
        from cellgen_platform.runner import SolveOutcome
        adef = A.get(seed["action"])
        arts = {k: v for k, v in seed["artifacts"].items() if k != "run_id"}
        objective = seed["metrics"].get("solver_objective")      # records from before scoring lack it
        objective = seed["objective"] if objective is None else objective
        outcome = SolveOutcome(run_id=str(seed["artifacts"].get("run_id") or ""), status=seed["status"], ok=True,
                               objective=objective, walltime=seed["walltime"],
                               metrics=dict(seed["metrics"]), artifacts=arts, layout=seed["layout"])
        with self._episode_lock(episode_id):
            cfg = self.state(episode_id)["config"]
            event_id, _ = self._append_event(episode_id, operator, "action", adef, {}, cfg,
                                             f"layout taken from {seed['episode_id']} step {seed['seq']}, not solved again")
            return self._solve_and_record(episode_id, event_id, ModelConfig(**{**cfg, **seed["config"]}), None,
                                          outcome=outcome)

    def relabel(self, episode_id: str, hindsight_goal: str) -> dict:
        """Hindsight relabeling: record what the episode actually achieved."""
        self.db.execute("UPDATE episodes SET hindsight_goal=? WHERE id=?", (hindsight_goal, episode_id))
        return self.episode(episode_id)

    def set_split(self, episode_id: str, split: str) -> dict:
        if split not in ("train", "test"):
            raise ServiceError("split must be train or test")
        self.db.execute("UPDATE episodes SET split=? WHERE id=?", (split, episode_id))
        return self.episode(episode_id)

    def _close(self, episode_id: str, outcome: str, summary: str) -> None:
        best = self._best_solve(episode_id)
        verified = bool(best and best["verifier"].get("pass"))
        status = outcome
        if outcome == "success" and not verified:
            # The verifier, not the operator, decides success.
            status = "unverified"
        elif outcome == "success" and "taken_over" in (self.episode(episode_id).get("tags") or []):
            # A human finished what the agent started: success, but not the agent's.
            status = "taken_over"
        self.db.execute("UPDATE episodes SET status=?, closed_at=?, outcome_note=?,"
                        " hindsight_goal=CASE WHEN hindsight_goal='' THEN ? ELSE hindsight_goal END WHERE id=?",
                        (status, now(), summary, summary, episode_id))

    def _fire_finish(self, episode_id: str) -> None:
        for hook in self.on_finish:
            try:
                hook(episode_id)
            except Exception:
                logger.exception(f"finish hook failed for {episode_id}")

    # ------------------------------------------------------------ external
    def record_external(self, *, cell: str, preset: str, config: dict | None, outcome,
                        operator: str = "script", tags: list[str] | None = None, task: str = "",
                        split: str = "train", artifact_id: str | None = None,
                        confidential: bool = False) -> str:
        """Record a solve that ran outside the platform (an experiment run, flow F9).

        The same path as an in-platform solve: a ``solve_full`` event carrying
        the config, then ``_solve_and_record`` with the given outcome (verifier,
        score, delta, model gaps, features), then close, so the ``on_finish``
        hooks fire. ``outcome`` is a ``SolveOutcome`` or a dict of its fields
        (``layout`` optional; parsed from ``artifacts["res"]`` when present).
        A solved outcome without layout files is recorded as unverified.
        """
        from cellgen_platform.runner import SolveOutcome

        tags = list(tags or [])
        if artifact_id and f"artifact:{artifact_id}" not in tags:
            tags.append(f"artifact:{artifact_id}")
        ep = self.create_episode(task=task or f"external run: {cell} on {preset}", operator=operator,
                                 config={**(config or {}), "cell": cell, "preset": preset},
                                 split=split, confidential=confidential, tags=tags)
        eid = ep["id"]
        cfg = ModelConfig(**ep["initial_config"])
        if not isinstance(outcome, SolveOutcome):
            o = dict(outcome or {})
            arts = {k: v for k, v in (o.get("artifacts") or {}).items() if v and Path(str(v)).is_file()}
            layout = o.get("layout")
            if layout is None and arts.get("res"):
                try:
                    from cellgen_platform.layout import metal_layers, parse_res
                    layout = parse_res(Path(arts["res"]).read_text(encoding="utf-8", errors="replace"),
                                       metal_layers(self.engine_src, cfg.preset))
                except Exception:  # a malformed .res must not lose the result
                    logger.exception(f"[{eid}] could not parse {arts['res']}")
            status = str(o.get("status") or "ERROR").upper()
            outcome = SolveOutcome(run_id=str(o.get("run_id") or ""), status=status, ok=status in SOLVED,
                                   objective=o.get("objective"), walltime=o.get("walltime"),
                                   metrics=dict(o.get("metrics") or {}), artifacts=arts, layout=layout,
                                   error=str(o.get("error") or ""))
        adef = A.get("solve_full" if cfg.enable_routing else "solve_placement_only")
        with self._episode_lock(eid):
            event_id, _ = self._append_event(eid, operator, "action", adef, adef.params(),
                                             cfg.model_dump(), "external run")
            result = self._solve_and_record(eid, event_id, cfg, None, outcome=outcome)
            verdict = result["verifier"]
            if not (outcome.layout or {}).get("placement") and verdict.get("pass"):
                # Nothing to check the layout against: never count it as verified.
                verdict = {**verdict, "pass": False,
                           "checks": {**verdict.get("checks", {}),
                                      "layout_files": {"pass": False, "reason": "no layout files from the run"}}}
                self.db.execute("UPDATE results SET verifier=? WHERE event_id=?", (dumps(verdict), event_id))
            solved = result["status"] in SOLVED
            summary = (f"external run {outcome.run_id}: {result['status']}"
                       + (f", score {result['objective']}" if result["objective"] is not None else ""))
            self._close(eid, "success" if solved else "abandoned", summary)
        self._fire_finish(eid)
        return eid

    # -------------------------------------------------------------- replay
    def replay(self, episode_id: str, operator: str = "replay") -> dict:
        """Re-run an episode's actions and compare each solve's status and objective.

        Geometry is not compared: the engine does not reproduce layouts even
        with a fixed seed (docs/solve-reproducibility.md), so replay checks the
        metrics, which it does reproduce.
        """
        src = self.episode(episode_id)
        events = [e for e in self.events(episode_id) if e["kind"] == "action" and e["action"] != "finish"]
        new = self.create_episode(task=f"replay of {episode_id}", operator=operator,
                                  config=src["initial_config"], parent_id=episode_id,
                                  confidential=bool(src["confidential"]), tags=["replay"])
        report = []
        for ev in events:
            try:
                out = self.execute(new["id"], ev["action"], ev["params"], operator)
                got = out.get("result") or {}
            except ServiceError as exc:
                got = {"status": "REJECTED", "error": str(exc)}
            want = ev.get("result") or {}
            same = (not want) or (want.get("status") == got.get("status")
                                  and _close_enough(want.get("objective"), got.get("objective")))
            report.append({"seq": ev["seq"], "action": ev["action"], "match": same,
                           "original": {k: want.get(k) for k in ("status", "objective")},
                           "replayed": {k: got.get(k) for k in ("status", "objective")}})
        self.close(new["id"], "success" if all(r["match"] for r in report) else "abandoned",
                   "replay", operator)
        return {"replay_episode": new["id"], "steps": report,
                "reproduced": all(r["match"] for r in report)}

    # ------------------------------------------------------------ netlists
    def save_netlist(self, text: str, name: str = "", confidential: bool = True) -> dict:
        _check_netlist(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        nid = f"nl_{digest[:10]}"
        path = self.netlist_dir / f"{nid}.cdl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        cells = _SUBCKT.findall(text)
        meta = {"id": nid, "name": name or cells[0], "sha256": digest, "cells": cells,
                "confidential": confidential, "created_at": now()}
        (self.netlist_dir / f"{nid}.json").write_text(dumps(meta), encoding="utf-8")
        return meta

    def netlist_exists(self, nid: str) -> bool:
        return (self.netlist_dir / f"{nid}.cdl").is_file()

    def netlist_meta(self, nid: str) -> dict:
        p = self.netlist_dir / f"{nid}.json"
        return loads(p.read_text(encoding="utf-8"), {}) if p.is_file() else {}

    def list_netlists(self) -> list[dict]:
        return sorted((loads(p.read_text(encoding="utf-8"), {}) for p in self.netlist_dir.glob("*.json")),
                      key=lambda m: -m.get("created_at", 0))

    # --------------------------------------------------------------- misc
    @staticmethod
    def action_versions() -> dict:
        return {n: a.version for n, a in A.REGISTRY.items()}

    def _episode_lock(self, episode_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(episode_id, threading.Lock())

    @staticmethod
    def _check_operator(operator: str) -> None:
        if operator not in OPERATORS:
            raise ServiceError(f"unknown operator {operator!r}; one of {OPERATORS}")

    @staticmethod
    def _check_access(ep, operator: str | None) -> None:
        """Confidential episodes are never shown to, or acted on by, a cloud model (F12)."""
        if operator == "cloud_model" and ep is not None and bool(ep["confidential"]):
            raise ServiceError("這是機密設計，雲端模型不能存取（confidential episode: not available to cloud models）",
                               403)


# ------------------------------------------------------------------ helpers
def _decode_episode(row: dict) -> dict:
    row = dict(row)
    row["initial_config"] = loads(row["initial_config"], {})
    row["versions"] = loads(row["versions"], {})
    row["tags"] = loads(row.get("tags"), [])
    row["confidential"] = bool(row.get("confidential"))
    return row


def _path(result: dict | None, key: str) -> Path | None:
    if not result:
        return None
    p = result.get("artifacts", {}).get(key)
    return Path(p) if p and Path(p).is_file() else None


def _strip_layout(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {k: v for k, v in r.items() if k != "layout"}


def _delta(previous: dict | None, status: str, objective: float | None, metrics: dict,
           prior_attempt: dict | None = None, *, passed: bool | None = None, routed: bool = True) -> dict:
    """What a solve changed. ``unrouted``: a placement without wires, the first half of a two-stage
    solve; ``verified_gained`` / ``verified_lost``: the verifier's verdict changed, so the two scores
    are not comparable (one of them is not a finished layout) and no score change is given."""
    solved = status in SOLVED
    half = {"unrouted": True} if solved and not routed else {}
    if previous is None:
        if prior_attempt is None:
            return {"baseline": True, "feasible": solved, **half}
        # Nothing solved before this step, but something was tried and failed.
        return {"baseline": False, "feasible": solved, "feasibility_gained": solved,
                "vs_seq": prior_attempt.get("seq"), **half}
    # A placement that cannot be routed loses nothing: there was no layout yet.
    was_half = bool((previous.get("delta") or {}).get("unrouted"))
    d: dict[str, Any] = {"baseline": False, "feasible": solved,
                         "feasibility_lost": not solved and not was_half, "vs_seq": previous.get("seq"), **half}
    was = (previous.get("verifier") or {}).get("pass")
    if solved and was is not None and passed is not None and was != passed:
        d["verified_gained" if passed else "verified_lost"] = True
        return d
    if solved and objective is not None and previous.get("objective") is not None:
        d["objective"] = round(objective - previous["objective"], 4)
        d["objective_rel"] = round((objective - previous["objective"]) / max(abs(previous["objective"]), 1e-9), 4)
    pm = previous.get("metrics") or {}
    for key in ("via_count", "wirelength", "solve_seconds", "cell_width"):
        if solved and key in metrics and key in pm:
            d[key] = round(metrics[key] - pm[key], 4)
    return d


_SUBCKT = re.compile(r"^\.SUBCKT\s+(\S+)", re.MULTILINE | re.IGNORECASE)


def _check_netlist(text: str) -> None:
    """Refuse what the engine cannot read, with a reason (it stops with a bare TypeError)."""
    if not _SUBCKT.search(text):
        raise ServiceError("no .SUBCKT found in the netlist")
    lines = [ln.strip() for ln in re.sub(r"\r?\n\s*\+", " ", text).splitlines()]
    devices = [ln for ln in lines if ln and ln[0] not in "*." and len(ln.split()) >= 6]
    if not devices:
        raise ServiceError("no transistors in the netlist: each needs a line like"
                           " 'MN0 drain gate source bulk nmos_rvt nfin=2'")
    if not any(re.search(r"\bnfin\s*=\s*\d", ln, re.IGNORECASE) for ln in devices):
        raise ServiceError("no transistor in the netlist has nfin: write it on every transistor line, e.g. nfin=2")


def _close_enough(a, b) -> bool:
    if a is None or b is None:
        return a == b
    return abs(a - b) <= 1e-6 * max(1.0, abs(a))


def _truncate(obj, limit: int = 20000):
    s = dumps(obj)
    return obj if len(s) <= limit else {"truncated": True, "preview": s[:limit]}


_ANSI = re.compile(r"\x1b\[[0-9;]*m")

_HINTS = {
    "INFEASIBLE": "no layout satisfies the model: free pinned transistors, change placement, or allow dummy "
                  "slots (enable_dummy_slots 2, then 4)",
    # Said instead once dummies are already allowed: repeating "add dummies"
    # sent agents up to count 4 again and again on cells it never helped.
    "INFEASIBLE_DUMMIES": "no layout satisfies the model even with {n} dummy slots allowed: more dummies rarely "
                          "help past this point. Free pinned transistors, set_hint a different placement, or "
                          "probe with relax_rule to find the blocking rule; if none of that routes, finish as "
                          "abandoned and say which rule blocked it.",
    "UNKNOWN": "time limit reached before any solution: raise time_limit or solve in two stages",
}


def _short_error(status: str, error: str | None, cfg: ModelConfig | None = None) -> str:
    """One readable line for the agent instead of the raw CP-SAT log (the full log stays in the artifacts)."""
    if not error:
        return ""
    clean = _ANSI.sub("", error)
    dummies = int(((cfg.overrides if cfg is not None else {}) or {}).get("insert_num_db") or 0)
    if status == "INFEASIBLE" and dummies >= 2:
        return f"{status}: {_HINTS['INFEASIBLE_DUMMIES'].format(n=dummies)}"
    if status in _HINTS:
        return f"{status}: {_HINTS[status]}"
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    return " | ".join(lines[-3:])[-400:]
