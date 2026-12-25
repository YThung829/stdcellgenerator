"""The explicit brain: knowledge a person can read, check and correct.

Four stores, one retrieval call:

* **Rules (the law)** -- every built-in CP-SAT constraint and every constraint
  block, one entry each, with how often it was relaxed and what happened.
* **Playbook** -- ACE-style strategy entries: a state condition, an action,
  and counts of how often it helped, hurt or did nothing, each count backed by
  episode ids. Updated only by *delta* operations (ADD an entry, COUNT an
  observation); never rewritten wholesale, which is what keeps detail from
  collapsing as knowledge accumulates. An entry is a ``candidate`` until it has
  ``threshold`` helpful observations and more helps than harms.
* **Wiki** -- markdown pages (Karpathy's LLM-wiki layout: index, patterns,
  actions, cases, rules). The ``<!-- auto -->`` block of a page is regenerated;
  everything else is human-owned and never touched.
* **Cases** -- each finished episode's state vector, what was done, and how
  much it improved; retrieved by vector similarity.

``query`` searches all four (SQLite FTS5 for text, cosine for cases) and also
returns the playbook entries whose condition matches the *current* state --
that is the context the local agent is given.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np
from loguru import logger

from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform import reflection as R
from cellgen_platform.db import Database, dumps, loads, now

AUTO_START = "<!-- auto:start (regenerated; edit outside this block) -->"
AUTO_END = "<!-- auto:end -->"

RESOURCE_POOR_PAGE = """# Pattern: INFEASIBLE on a resource-poor process

## Symptoms

solve_full returns INFEASIBLE on a process with fewer tracks than usual (a 3T row map, closed M0, M1 or
M2 tracks via `blocked_tracks`), while the same cell routes on the roomier process.

## What you may change

The process is fixed for the episode: no extra tracks, no pitch or gear-ratio change, and loosening a rule
fails the verifier. What remains is placement and width.

## Ladder (measured on FinFET 3T and 3T with every third M1 closed)

1. Placement first: enable_mirror, then fix_instances / set_hint to try another order. Cheap; no width cost.
2. enable_dummy_slots count 2, then solve_full. On FinFET_3T_SH this rescued AOI21 and OAI22 at about
   +44-57% width.
3. enable_dummy_slots count 4, then solve_full. Sometimes cheaper than 2 (3T + M1C3: AOI21 9076 -> 9028,
   OAI22 11092 -> 11036): the solver gets more freedom to place the breaks. Compare scores, keep the lower.
4. Nothing after 4: finish as abandoned. Do not relax a rule to get a layout; it will not verify.
"""
SOLVED = {"OPTIMAL", "FEASIBLE"}


# ------------------------------------------------------------- conditions
def condition_tags(named: dict) -> list[str]:
    """Discretise a state into the tags a playbook condition is made of.

    Coarse on purpose: a condition has to recur to accumulate evidence.
    """
    tags = []
    t = named.get("transistors", 0)
    tags.append("size:small" if t <= 4 else "size:medium" if t <= 10 else "size:large")
    if not named.get("solved"):
        tags.append("state:unsolved")
    else:
        wl = named.get("wirelength") or 0
        if wl and named.get("wl_m2", 0) / wl > 0.6:
            tags.append("routing:m2_heavy")
        if named.get("via_count", 0) > 2 * max(1, t):
            tags.append("routing:via_heavy")
        if named.get("congestion_hot_frac", 0) > 0.3:
            tags.append("routing:hotspot")
    if named.get("pinned"):
        tags.append("model:pinned")
    if not named.get("routing_enabled", 1):
        tags.append("model:placement_only")
    if named.get("disabled_builtins"):
        tags.append("model:relaxed_rules")
    return tags


TAG_TEXT = {
    "size:small": "small cell (<=4 transistors)", "size:medium": "medium cell (5-10 transistors)",
    "size:large": "large cell (>10 transistors)", "state:unsolved": "no feasible solution yet",
    "routing:m2_heavy": "M2 carries >60% of the wire", "routing:via_heavy": "many vias per transistor",
    "routing:hotspot": "wiring concentrated in one column band", "model:pinned": "some transistors pinned",
    "model:placement_only": "placement-only model", "model:relaxed_rules": "built-in rules relaxed",
}


def action_key(action: str, params: dict) -> str:
    salient = {k: v for k, v in sorted(params.items())
               if k not in ("time_limit", "seed", "summary", "outcome") and v not in (None, [], {})}
    if action in ("set_hint", "fix_instances", "enable_mirror", "unfix_instances"):
        # Which transistor is not transferable between cells; how many is.
        salient = {k: (len(v) if isinstance(v, list) else v) for k, v in salient.items()}
    return action + (json.dumps(salient, sort_keys=True, ensure_ascii=False) if salient else "")


def classify(delta: dict, verifier: dict) -> str:
    if delta.get("baseline"):
        return "baseline"
    if delta.get("feasibility_lost"):
        return "harmful"
    if delta.get("feasible") is False:
        return "neutral"           # still INFEASIBLE, as it was before this step
    if verifier and verifier.get("pass") is False:
        return "harmful"
    if delta.get("feasibility_gained"):
        return "helpful"           # INFEASIBLE before, a verified layout now
    d = delta.get("objective")
    if d is None:
        return "neutral"
    if d < -1e-9:
        return "helpful"
    if d > 1e-9:
        return "harmful"
    via = delta.get("via_count") or 0
    return "helpful" if via < 0 else "neutral"


class Knowledge:
    def __init__(self, db: Database, wiki_dir: Path, *, threshold: int = 3,
                 engine_version: str = "unknown", llm=None, reflector_rounds: int = 2,
                 max_insights: int = 150, dedup_threshold: float = 0.8, similarity=None,
                 gated: bool = True):
        self.db = db
        self.wiki_dir = Path(wiki_dir)
        self.threshold = threshold
        self.engine_version = engine_version
        self.llm = llm  # optional callable(prompt) -> str: the ACE Reflector and Curator
        self.reflector_rounds = max(1, reflector_rounds)
        self.max_insights = max_insights
        self.dedup_threshold = dedup_threshold
        self.similarity = similarity or R.similarity
        # False only for the ACE-style ablation (experiment 1): reflector tags
        # count without verifier backing and new insights go live at once.
        self.gated = gated

    # ------------------------------------------------------------ bootstrap
    def bootstrap(self, rules: list[dict], blocks: list[dict]) -> None:
        """Seed the wiki and the rule pages, then rebuild the text index."""
        self.wiki_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("patterns", "actions", "cases", "rules"):
            (self.wiki_dir / sub).mkdir(exist_ok=True)
        for adef in A.REGISTRY.values():
            self._ensure_page(f"actions/{adef.name}.md", f"# {adef.name}\n\n{adef.description}\n\n"
                              "## Notes\n\n(Write what you know about when this action works.)\n")
        for rule in rules:
            self._ensure_page(f"rules/{rule['id']}.md",
                              f"# Rule {rule['id']}\n\nBuilt-in constraint in `core/{rule['module']}.py`"
                              f" (`{rule['name']}`).\n\n{rule.get('description') or ''}\n\n## Notes\n\n")
        for b in blocks:
            self._ensure_page(f"rules/block.{b['id']}.md",
                              f"# Block {b['id']}\n\nConstraint block from {b['origin']}, stage "
                              f"`{b.get('stage') or '?'}`.\n\n{b.get('description') or ''}\n\n## Notes\n\n")
        self._ensure_page("index.md", "# Knowledge index\n\nStart here. Sections:\n\n"
                          "* [rules/](rules/) -- the law: built-in constraints and constraint blocks\n"
                          "* [actions/](actions/) -- one page per action: when it helps, when it hurts\n"
                          "* [patterns/](patterns/) -- problem patterns: symptoms, how to recognise, causes\n"
                          "* [cases/](cases/) -- representative episodes\n"
                          "* playbook -- strategy entries with counts (in the database, see the Knowledge tab)\n")
        self._ensure_page("patterns/resource-poor-process.md", RESOURCE_POOR_PAGE)
        self._rules_meta = {r["id"]: r for r in rules}
        self.refresh_pages()
        self.reindex()

    def _ensure_page(self, rel: str, body: str) -> None:
        p = self.wiki_dir / rel
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body + f"\n{AUTO_START}\n{AUTO_END}\n", encoding="utf-8")

    def _set_auto(self, rel: str, text: str) -> None:
        p = self.wiki_dir / rel
        if not p.exists():
            return
        body = p.read_text(encoding="utf-8")
        block = f"{AUTO_START}\n{text.strip()}\n{AUTO_END}"
        if AUTO_START in body and AUTO_END in body:
            body = re.sub(re.escape(AUTO_START) + r".*?" + re.escape(AUTO_END), lambda _m: block,
                          body, flags=re.DOTALL)
        else:
            body = body.rstrip() + "\n\n" + block + "\n"
        p.write_text(body, encoding="utf-8")

    # ---------------------------------------------------------------- ingest
    def ingest(self, episode_id: str, service) -> dict:
        """Reflect on a finished episode and apply delta updates (ACE Reflector + Curator)."""
        ep = service.episode(episode_id, full=True)
        if "replay" in ep.get("tags", []):
            return {"skipped": "replay"}
        if ep.get("split") == "test":
            # Held-out evaluation episodes must not teach the brain the exam.
            return {"skipped": "test split"}
        ops = Counter()
        prev_named = None
        cfg = ep["initial_config"]
        netlist = service._netlist_stats(cfg)
        last_result = None
        for ev in ep["events"]:
            if ev["kind"] != "action":
                continue
            res = ev.get("result")
            if ev["action"] and A.REGISTRY.get(ev["action"]) and A.REGISTRY[ev["action"]].solves and res:
                before = prev_named if prev_named is not None else F.featurize(cfg, None, netlist)[1]
                verdict = classify(res.get("delta") or {}, res.get("verifier") or {})
                if verdict != "baseline":
                    entry = self._observe(before, ev, verdict, episode_id, pending_from=ep["events"])
                    ops[f"{entry['op']}:{verdict}"] += 1
                layout_metrics = {k: v for k, v in (res.get("metrics") or {}).items()}
                last_result = {**res, "layout_metrics": layout_metrics}
                prev_named = F.featurize(ev["config_after"] or cfg, last_result, netlist)[1]
            if ev.get("config_after"):
                cfg = ev["config_after"]
        # Rules relaxed in this episode: per-rule outcome stats live on the rule page.
        self._record_case(ep, service)
        self.refresh_pages()
        self.reindex()
        out = {"episode": episode_id, "ops": dict(ops)}
        if self.llm is not None:
            try:
                out["reflection"] = self.reflect(ep)
            except Exception:
                logger.exception("ACE reflector failed")
        return out

    def _observe(self, before: dict, ev: dict, verdict: str, episode_id: str, pending_from=None) -> dict:
        """COUNT on the matching entry, or ADD a candidate. Never rewrites text."""
        tags = condition_tags(before)
        # The decisive configuration change is often a non-solving action
        # just before the solve (set weights, then solve): attribute to it.
        akey, aname = self._attributed_action(ev, pending_from)
        ckey = " & ".join(tags)
        row = self.db.one("SELECT * FROM playbook WHERE condition=? AND action=?", (ckey, akey))
        if row is None:
            pid = self._next_id()
            advice = f"Try {akey} (then solve)" if not A.REGISTRY.get(aname, A.REGISTRY["solve_full"]).solves \
                else f"Try {akey}"
            self.db.execute(
                "INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, conditions,"
                " evidence, applies_to) VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, now(), now(), ckey, advice, akey, dumps(tags), dumps([]),
                 dumps({"engine": self.engine_version})))
            self._log(pid, "ADD", {"condition": ckey, "action": akey}, episode_id)
            row = self.db.one("SELECT * FROM playbook WHERE id=?", (pid,))
            op = "add"
        else:
            op = "count"
        self._count(row["id"], verdict, episode_id, ev["seq"])
        return {"id": row["id"], "op": op}

    @staticmethod
    def _attributed_action(ev: dict, events: list | None) -> tuple[str, str]:
        if events and ev["action"] in ("solve_full",):
            prior = [e for e in events if e["seq"] < ev["seq"] and e["kind"] == "action"]
            changes = []
            for e in reversed(prior):
                adef = A.REGISTRY.get(e["action"])
                if adef is None or adef.solves or e["action"] in ("finish", "load_cell"):
                    break
                changes.append(action_key(e["action"], e["params"]))
            if changes:
                key = " + ".join(reversed(changes))
                return key, prior[-1]["action"]
        return action_key(ev["action"], ev["params"]), ev["action"]

    def _promote(self, pid: str) -> None:
        r = self.db.one("SELECT helpful, harmful, status, action FROM playbook WHERE id=?", (pid,))
        if r["status"] in ("retired",):
            return
        if r["helpful"] >= self.threshold and r["helpful"] > r["harmful"]:
            new = "active"
        elif r["harmful"] >= self.threshold and r["harmful"] > 2 * r["helpful"]:
            new = "avoid"
        else:
            new = "candidate"
        if not self.gated and r["action"] is None and new == "candidate":
            new = "active"  # ungated ablation: an insight is live from the start
        if new != r["status"]:
            self.db.execute("UPDATE playbook SET status=? WHERE id=?", (new, pid))
            self._log(pid, "STATUS", {"from": r["status"], "to": new}, None)

    def _next_id(self, prefix: str = "pb") -> str:
        ids = [r["id"] for r in self.db.query("SELECT id FROM playbook WHERE id LIKE ?", (f"{prefix}-%",))]
        n = max((int(i.split("-")[1]) for i in ids if i.split("-")[1].isdigit()), default=0)
        return f"{prefix}-{n + 1:04d}"

    def _log(self, pid, op, detail, episode_id):
        self.db.execute("INSERT INTO playbook_log (ts, entry_id, op, detail, episode_id) VALUES (?,?,?,?,?)",
                        (now(), pid, op, dumps(detail), episode_id))

    def _record_case(self, ep: dict, service) -> None:
        solves = [e for e in ep["events"] if e.get("result") and e["result"]["status"] != "QUERY"]
        if not solves:
            return
        objs = [e["result"]["objective"] for e in solves
                if e["result"]["status"] in SOLVED and e["result"]["objective"] is not None]
        improvement = None
        if len(objs) >= 2 and objs[0]:
            improvement = round((objs[0] - min(objs)) / abs(objs[0]), 4)
        st = ep["state"]
        acts = [action_key(e["action"], e["params"]) for e in ep["events"]
                if e["kind"] == "action" and e["action"] not in ("finish",)]
        self.db.execute(
            "INSERT OR REPLACE INTO cases (episode_id, created_at, cell, preset, vector, summary, actions,"
            " outcome, improvement) VALUES (?,?,?,?,?,?,?,?,?)",
            (ep["id"], now(), st["config"]["cell"], st["config"]["preset"], dumps(st["vector"]),
             st["summary"], dumps(acts), ep["status"], improvement))

    # ----------------------------------------------- ACE reflector / curator
    def reflect(self, ep: dict, *, count_tags: bool | None = None) -> dict:
        """Reflector -> Curator -> deterministic merge on one finished episode.

        ``count_tags`` defaults to "only the first time this episode is
        reflected", so offline epochs can add insights again without counting
        the same evidence twice.
        """
        if self.llm is None:
            return {"skipped": "no reflector model"}
        eid = ep["id"]
        if count_tags is None:
            count_tags = self.db.one("SELECT id FROM playbook_log WHERE op='REFLECTED' AND episode_id=?",
                                     (eid,)) is None
        evidence = R.episode_evidence(ep)
        shown = [r for r in (self.db.one("SELECT * FROM playbook WHERE id=?", (pid,))
                             for pid in R.shown_bullet_ids(ep.get("messages") or [])) if r]
        bullets = "\n".join(f"[{r['id']}] ({r['status']}) when {r['condition'] or 'any state'}: "
                            f"{r['advice']}" for r in shown) or "(none)"
        st = ep.get("state") or {}
        original = R.REFLECTOR_PROMPT.format(
            task=ep.get("task") or "", outcome=ep.get("status"), summary=ep.get("summary") or "",
            state=st.get("summary") or "", preset=(st.get("config") or {}).get("preset", ""),
            steps=R.episode_trace(ep), bullets=bullets)
        reflection, rounds = R.parse_json(self.llm(original)), 1
        while reflection is not None and rounds < self.reflector_rounds:
            better = R.parse_json(self.llm(R.REFINE_PROMPT.format(
                previous=json.dumps(reflection, ensure_ascii=False), original=original)))
            rounds += 1
            if better is None or better == reflection:
                break
            reflection = better
        if reflection is None:
            self._log("-", "REFLECTED", {"rounds": rounds, "error": "reflector returned no JSON"}, eid)
            return {"rounds": rounds, "error": "reflector returned no JSON"}

        tagged, ignored = [], []
        shown_ids = {r["id"] for r in shown}
        for t in reflection.get("bullet_tags") or []:
            pid, tag = (t or {}).get("id"), (t or {}).get("tag")
            if pid not in shown_ids or tag not in R.TAGS:
                continue
            if self.gated and not R.admissible(tag, evidence):
                ignored.append({"id": pid, "tag": tag, "why": "not backed by the verifier"})
                continue
            if count_tags:
                self._count(pid, tag, eid, None, source="reflector")
            tagged.append({"id": pid, "tag": tag})

        added, merged = [], []
        insight = str(reflection.get("key_insight") or "").strip()
        if insight and insight.lower() not in ("none", "n/a"):
            ops = self._curate(reflection, ep)
            for op in ops:
                res = self._add_insight(op["conditions"], op["content"], eid)
                (added if res["op"] == "add" else merged).append(res["id"])
        self._log("-", "REFLECTED", {"rounds": rounds, "tagged": tagged, "ignored": ignored,
                                     "added": added, "merged": merged}, eid)
        if added:
            self.refine()
            self.reindex()
        return {"rounds": rounds, "tagged": tagged, "ignored": ignored, "added": added, "merged": merged}

    def _curate(self, reflection: dict, ep: dict) -> list[dict]:
        st = ep.get("state") or {}
        tags = condition_tags(st.get("features") or {})
        related = [r for r in self.db.query("SELECT * FROM playbook WHERE status != 'retired'")
                   if set(loads(r["conditions"], [])) & set(tags) or not loads(r["conditions"], [])][:20]
        existing = "\n".join(f"[{r['id']}] when {r['condition'] or 'any state'}: {r['advice']}"
                             for r in related) or "(none)"
        vocab = "\n".join(f"  {k}: {v}" for k, v in TAG_TEXT.items())
        reply = R.parse_json(self.llm(R.CURATOR_PROMPT.format(
            vocabulary=vocab, reflection=json.dumps(reflection, ensure_ascii=False), existing=existing)))
        ops = []
        for op in (reply or {}).get("operations") or []:
            if not isinstance(op, dict) or op.get("type") != "ADD":
                continue
            content = re.sub(r"\s+", " ", str(op.get("content") or "")).strip()[:300]
            conds = [c for c in op.get("conditions") or [] if c in TAG_TEXT]
            if len(content) < 12:
                continue
            ops.append({"conditions": sorted(set(conds)), "content": content})
        return ops[:2]

    def _add_insight(self, conditions: list[str], content: str, episode_id: str | None) -> dict:
        """Append an insight, unless one under the same condition already says it."""
        ckey = " & ".join(conditions)
        for r in self.db.query("SELECT * FROM playbook WHERE action IS NULL AND condition=? AND status != 'retired'",
                               (ckey,)):
            if self.similarity(r["advice"], content) >= self.dedup_threshold:
                self._log(r["id"], "DEDUP", {"content": content}, episode_id)
                return {"id": r["id"], "op": "merge"}
        pid = self._next_id("in")
        self.db.execute(
            "INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, conditions,"
            " evidence, applies_to, source, status) VALUES (?,?,?,?,?,NULL,?,?,?,?,?)",
            (pid, now(), now(), ckey, content, dumps(conditions), dumps([]),
             dumps({"engine": self.engine_version}), "curator",
             "candidate" if self.gated else "active"))
        self._log(pid, "ADD", {"condition": ckey, "content": content, "by": "curator"}, episode_id)
        return {"id": pid, "op": "add"}

    def _count(self, pid: str, verdict: str, episode_id: str, seq, source: str = "solve") -> None:
        row = self.db.one("SELECT * FROM playbook WHERE id=?", (pid,))
        column = {"helpful": "helpful", "harmful": "harmful"}.get(verdict, "neutral")
        evidence = loads(row["evidence"], [])
        evidence.append({"episode": episode_id, "seq": seq, "verdict": verdict, "source": source})
        self.db.execute(f"UPDATE playbook SET {column}={column}+1, evidence=?, updated_at=? WHERE id=?",
                        (dumps(evidence[-200:]), now(), pid))
        self._log(pid, "COUNT", {"verdict": verdict, "seq": seq, "source": source}, episode_id)
        self._promote(pid)

    def refine(self, force: bool = False) -> dict:
        """ACE grow-and-refine, lazy: merge near-duplicates and retire dead weight
        once the insights pass ``max_insights`` (or when forced)."""
        live = self.db.query("SELECT * FROM playbook WHERE action IS NULL AND status != 'retired' ORDER BY id")
        if not force and len(live) <= self.max_insights:
            return {"merged": [], "retired": []}
        merged, retired = [], []
        gone: set[str] = set()
        for i, a in enumerate(live):
            if a["id"] in gone:
                continue
            for b in live[i + 1:]:
                if b["id"] in gone or a["condition"] != b["condition"]:
                    continue
                if self.similarity(a["advice"], b["advice"]) >= self.dedup_threshold:
                    keep, drop = (a, b) if (a["helpful"] + a["harmful"]) >= (b["helpful"] + b["harmful"]) else (b, a)
                    ev = loads(keep["evidence"], []) + loads(drop["evidence"], [])
                    self.db.execute(
                        "UPDATE playbook SET helpful=helpful+?, harmful=harmful+?, neutral=neutral+?, evidence=?,"
                        " updated_at=? WHERE id=?",
                        (drop["helpful"], drop["harmful"], drop["neutral"], dumps(ev[-200:]), now(), keep["id"]))
                    self.db.execute("UPDATE playbook SET status='retired', updated_at=? WHERE id=?", (now(), drop["id"]))
                    self._log(drop["id"], "MERGE", {"into": keep["id"]}, None)
                    self._promote(keep["id"])
                    gone.add(drop["id"])
                    merged.append({"from": drop["id"], "into": keep["id"]})
                    if drop is a:
                        break
        live = [r for r in self.db.query("SELECT * FROM playbook WHERE action IS NULL AND status != 'retired'"
                                         " ORDER BY id")]
        # Beyond the cap, the oldest unproven insights with no helpful evidence go first.
        excess = len(live) - self.max_insights
        if excess > 0:
            stale = sorted((r for r in live if r["status"] in ("candidate", "avoid") and r["helpful"] == 0),
                           key=lambda r: (r["status"] != "avoid", r["updated_at"]))
            for r in stale[:excess]:
                self.db.execute("UPDATE playbook SET status='retired', updated_at=? WHERE id=?", (now(), r["id"]))
                self._log(r["id"], "RETIRE", {"why": "low utility, over the size cap"}, None)
                retired.append(r["id"])
        return {"merged": merged, "retired": retired}

    def reflect_offline(self, service, *, epochs: int = 1, limit: int | None = None) -> dict:
        """ACE offline adaptation: reflect over closed train episodes, several passes.

        Tags are counted only on an episode's first reflection; later epochs can
        only add or merge insights."""
        if self.llm is None:
            return {"skipped": "no reflector model"}
        rows = self.db.query("SELECT id FROM episodes WHERE status != 'open' AND split = 'train'"
                             " AND tags NOT LIKE '%replay%' ORDER BY created_at")
        if limit:
            rows = rows[-limit:]
        totals = Counter()
        for _ in range(max(1, epochs)):
            for row in rows:
                out = self.reflect(service.episode(row["id"], full=True))
                totals["episodes"] += 1
                totals["added"] += len(out.get("added", []))
                totals["merged"] += len(out.get("merged", []))
                totals["tagged"] += len(out.get("tagged", []))
                totals["errors"] += "error" in out
        self.refine(force=True)
        self.reindex()
        return dict(totals)

    # ----------------------------------------------------------------- pages
    def refresh_pages(self) -> None:
        """Regenerate the auto blocks: action stats, rule stats, playbook digest."""
        rows = self.db.query(
            "SELECT v.action, r.status, r.delta, r.verifier FROM events v JOIN results r ON r.event_id=v.id"
            " WHERE r.status != 'QUERY'")
        stats: dict[str, Counter] = {}
        for r in rows:
            c = stats.setdefault(r["action"], Counter())
            c[classify(loads(r["delta"], {}), loads(r["verifier"], {}))] += 1
            c["runs"] += 1
        for name in A.REGISTRY:
            c = stats.get(name, Counter())
            entries = self.db.query("SELECT id, condition, helpful, harmful, status FROM playbook"
                                    " WHERE action LIKE ? ORDER BY helpful DESC LIMIT 10", (f"%{name}%",))
            lines = [f"Observed solves: {c['runs']} (helpful {c['helpful']}, harmful {c['harmful']}, "
                     f"neutral {c['neutral']}, baseline {c['baseline']})"]
            for e in entries:
                lines.append(f"* [{e['id']}] when {e['condition']}: +{e['helpful']} / -{e['harmful']} ({e['status']})")
            self._set_auto(f"actions/{name}.md", "\n".join(lines))

        relaxed = self.db.query(
            "SELECT v.config_after, r.status, r.verifier FROM events v JOIN results r ON r.event_id=v.id"
            " WHERE r.status != 'QUERY' AND v.config_after LIKE '%disabled_builtins\": [\"%'")
        per_rule: dict[str, Counter] = {}
        for r in relaxed:
            cfg = loads(r["config_after"], {})
            for rid in cfg.get("disabled_builtins", []):
                c = per_rule.setdefault(rid, Counter())
                c["runs"] += 1
                c["solved"] += r["status"] in SOLVED
                c["verified"] += bool(loads(r["verifier"], {}).get("pass"))
        for p in (self.wiki_dir / "rules").glob("*.md"):
            rid = p.stem
            c = per_rule.get(rid, Counter())
            self._set_auto(f"rules/{p.name}",
                           f"Times solved with this rule relaxed: {c['runs']}; feasible {c['solved']}; "
                           f"verifier-clean {c['verified']}.")

    def reindex(self) -> None:
        with self.db.transaction() as db:
            db.execute("DELETE FROM knowledge_fts")
            for p in sorted(self.wiki_dir.rglob("*.md")):
                rel = p.relative_to(self.wiki_dir).as_posix()
                kind = "rule" if rel.startswith("rules/") else "wiki"
                text = p.read_text(encoding="utf-8", errors="replace")
                title = text.splitlines()[0].lstrip("# ") if text else rel
                db.execute("INSERT INTO knowledge_fts (doc_id, kind, title, body) VALUES (?,?,?,?)",
                           (rel, kind, title, text))
            for e in db.query("SELECT * FROM playbook"):
                cond_text = " ; ".join(TAG_TEXT.get(t, t) for t in loads(e["conditions"], []))
                db.execute("INSERT INTO knowledge_fts (doc_id, kind, title, body) VALUES (?,?,?,?)",
                           (e["id"], "playbook", f"[{e['id']}] {e['action'] or 'insight'}",
                            f"{e['condition']} {cond_text} -> {e['advice']} "
                            f"helpful {e['helpful']} harmful {e['harmful']} {e['status']}"))

    # ----------------------------------------------------------------- query
    def query(self, text: str, limit: int = 6, state: dict | None = None) -> dict:
        hits = self._text_search(text, limit)
        out = {"query": text, "hits": hits}
        if state is not None:
            tags = condition_tags(state.get("features", {}))
            out["state_condition"] = tags
            out["playbook"] = self.matching_playbook(tags, limit)
            out["similar_cases"] = self.similar_cases(state.get("vector"), limit=3)
        return out

    def _text_search(self, text: str, limit: int) -> list[dict]:
        terms = [t for t in re.split(r"[\s,;:]+", text) if t]
        rows: list[dict] = []
        long_terms = [t for t in terms if len(t) >= 3]
        if long_terms:
            q = " OR ".join('"' + t.replace('"', '""') + '"' for t in long_terms)
            try:
                rows = self.db.query(
                    "SELECT doc_id, kind, title, snippet(knowledge_fts, 3, '[', ']', ' … ', 24) AS snippet,"
                    " bm25(knowledge_fts) AS score FROM knowledge_fts WHERE knowledge_fts MATCH ?"
                    " ORDER BY score LIMIT ?", (q, limit))
            except Exception:
                rows = []
        if not rows and terms:
            like = f"%{terms[0]}%"
            rows = self.db.query("SELECT doc_id, kind, title, substr(body, 1, 200) AS snippet FROM knowledge_fts"
                                 " WHERE body LIKE ? OR title LIKE ? LIMIT ?", (like, like, limit))
        return rows

    def matching_playbook(self, tags: list[str], limit: int = 6, include_candidates: bool = False) -> list[dict]:
        rows = self.db.query("SELECT * FROM playbook WHERE status IN ('active','avoid'"
                             + (",'candidate'" if include_candidates else "") + ")")
        tagset = set(tags)
        scored = []
        for r in rows:
            cond = set(loads(r["conditions"], []))
            if not cond <= tagset:
                continue
            total = r["helpful"] + r["harmful"] + r["neutral"]
            rate = (r["helpful"] + 1) / (total + 2)
            scored.append((len(cond), rate, r))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        return [_pb_view(r) for _, _, r in scored[:limit]]

    def similar_cases(self, vector: list[float] | None, limit: int = 3) -> list[dict]:
        if not vector:
            return []
        rows = self.db.query("SELECT * FROM cases")
        if not rows:
            return []
        mat = np.array([loads(r["vector"]) for r in rows], dtype=float)
        v = np.array(vector, dtype=float)
        if mat.shape[1] != v.shape[0]:
            return []
        scale = mat.std(axis=0) + 1e-6
        m, q = mat / scale, v / scale
        sims = (m @ q) / (np.linalg.norm(m, axis=1) * (np.linalg.norm(q) or 1.0) + 1e-9)
        order = np.argsort(-sims)[:limit]
        return [{"episode_id": rows[i]["episode_id"], "similarity": round(float(sims[i]), 3),
                 "cell": rows[i]["cell"], "outcome": rows[i]["outcome"],
                 "improvement": rows[i]["improvement"], "actions": loads(rows[i]["actions"], [])}
                for i in order]

    def context_for_agent(self, state: dict, limit: int = 5) -> str:
        """The explicit-brain section of the local agent's prompt."""
        tags = condition_tags(state.get("features", {}))
        lines = [f"State condition: {', '.join(TAG_TEXT.get(t, t) for t in tags)}"]
        pb = self.matching_playbook(tags, limit)
        # "VERIFIED" is earned by verified solves, never by status alone (an
        # ungated store marks insights active with no evidence behind them).
        proven = [e for e in pb if e["status"] == "avoid"
                  or (e["status"] == "active" and e["helpful"] >= self.threshold)]
        if proven:
            lines.append("Playbook for this condition:")
            for e in proven:
                verb = "AVOID" if e["status"] == "avoid" else "VERIFIED, DO"
                what = e["action"] or e["advice"]
                lines.append(f"  [{e['id']}] {verb} {what} -- helped {e['helpful']}x, hurt {e['harmful']}x")
        else:
            lines.append("Playbook: no verified strategy for this condition yet; explore.")
        # A new insight is unproven until episodes that used it verify better
        # layouts; show a couple so they can earn (or lose) that evidence.
        # Picked from insights alone: action entries used to fill the top-N and
        # crowd every insight out, so none was ever shown or tested.
        shown = {e["id"] for e in proven}
        fresh = [e for e in self.matching_playbook(tags, 10**6, include_candidates=True)
                 if e["kind"] == "insight" and e["id"] not in shown and e["status"] != "avoid"][:2]
        for e in fresh:
            lines.append(f"  [{e['id']}] UNPROVEN insight (cite this id in your note if you try it): {e['advice']}")
        cases = self.similar_cases(state.get("vector"), 2)
        for c in cases:
            lines.append(f"Similar case {c['episode_id']} ({c['cell']}, {c['outcome']}, improvement "
                         f"{c['improvement']}): {' -> '.join(c['actions'][:6])}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ lint
    def lint(self, service) -> dict:
        """Recount every entry from the episode database and flag what is off."""
        recount: dict[tuple, Counter] = {}
        closed = self.db.query("SELECT id FROM episodes WHERE status != 'open' AND tags NOT LIKE '%replay%'"
                               " AND split != 'test'")
        for row in closed:
            ep = service.episode(row["id"], full=True)
            netlist = service._netlist_stats(ep["initial_config"])
            cfg = ep["initial_config"]
            prev_named = None
            for ev in ep["events"]:
                res = ev.get("result")
                adef = A.REGISTRY.get(ev["action"] or "")
                if ev["kind"] == "action" and adef and adef.solves and res:
                    before = prev_named if prev_named is not None else F.featurize(cfg, None, netlist)[1]
                    verdict = classify(res.get("delta") or {}, res.get("verifier") or {})
                    if verdict != "baseline":
                        akey, _ = self._attributed_action(ev, ep["events"])
                        recount.setdefault((" & ".join(condition_tags(before)), akey), Counter())[verdict] += 1
                    prev_named = F.featurize(ev["config_after"] or cfg,
                                             {**res, "layout_metrics": res.get("metrics")}, netlist)[1]
                if ev.get("config_after"):
                    cfg = ev["config_after"]
        flagged = []
        for e in self.db.query("SELECT * FROM playbook WHERE action IS NOT NULL"):
            c = recount.get((e["condition"], e["action"]), Counter())
            notes = []
            if (c["helpful"], c["harmful"]) != (e["helpful"], e["harmful"]):
                notes.append(f"counts drifted: stored +{e['helpful']}/-{e['harmful']}, "
                             f"recomputed +{c['helpful']}/-{c['harmful']}")
            applies = loads(e["applies_to"], {})
            if applies.get("engine") and applies["engine"] != self.engine_version:
                notes.append(f"learned on engine {applies['engine']}, now {self.engine_version}: re-verify")
            if e["helpful"] and e["harmful"] and min(e["helpful"], e["harmful"]) / max(e["helpful"], e["harmful"]) > 0.6:
                notes.append("contradictory: helps and hurts about equally; condition is probably too coarse")
            note = "; ".join(notes)
            if note != e["lint_note"]:
                self.db.execute("UPDATE playbook SET lint_note=? WHERE id=?", (note, e["id"]))
            if note:
                flagged.append({"id": e["id"], "note": note})
        return {"entries": len(self.db.query("SELECT id FROM playbook")), "flagged": flagged,
                "episodes_scanned": len(closed)}

    # ----------------------------------------------------------- human edits
    def edit_entry(self, pid: str, *, advice: str | None = None, status: str | None = None,
                   editor: str = "human") -> dict:
        if status and status not in ("candidate", "active", "avoid", "retired"):
            raise ValueError("bad status")
        if advice is not None:
            self.db.execute("UPDATE playbook SET advice=?, updated_at=?, source=? WHERE id=?",
                            (advice, now(), f"edited:{editor}", pid))
        if status is not None:
            self.db.execute("UPDATE playbook SET status=?, updated_at=? WHERE id=?", (status, now(), pid))
        self._log(pid, "EDIT", {"advice": advice, "status": status, "by": editor}, None)
        self.reindex()
        return _pb_view(self.db.one("SELECT * FROM playbook WHERE id=?", (pid,)))

    def playbook(self) -> list[dict]:
        return [_pb_view(r) for r in self.db.query("SELECT * FROM playbook ORDER BY id")]

    def wiki_tree(self) -> list[dict]:
        return [{"path": p.relative_to(self.wiki_dir).as_posix(), "size": p.stat().st_size}
                for p in sorted(self.wiki_dir.rglob("*.md"))]

    def read_page(self, rel: str) -> str:
        p = (self.wiki_dir / rel).resolve()
        if self.wiki_dir.resolve() not in p.parents or not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_text(encoding="utf-8")

    def write_page(self, rel: str, body: str) -> None:
        p = (self.wiki_dir / rel).resolve()
        if self.wiki_dir.resolve() not in p.parents or p.suffix != ".md":
            raise FileNotFoundError(rel)
        old = p.read_text(encoding="utf-8") if p.exists() else ""
        # The auto block belongs to the system: keep the current one.
        if AUTO_START in old:
            auto = old[old.index(AUTO_START): old.index(AUTO_END) + len(AUTO_END)]
            body = re.sub(re.escape(AUTO_START) + r".*?" + re.escape(AUTO_END), "", body, flags=re.DOTALL).rstrip()
            body = body + "\n\n" + auto + "\n"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        self.reindex()


def _pb_view(r: dict) -> dict:
    tags = loads(r["conditions"], [])
    total = r["helpful"] + r["harmful"] + r["neutral"]
    return {"id": r["id"], "kind": "action" if r["action"] else "insight", "condition": r["condition"],
            "condition_text": [TAG_TEXT.get(t, t) for t in tags], "action": r["action"],
            "advice": r["advice"], "helpful": r["helpful"], "harmful": r["harmful"], "neutral": r["neutral"],
            "success_rate": round((r["helpful"]) / total, 3) if total else None,
            "status": r["status"], "evidence": loads(r["evidence"], [])[-20:],
            "applies_to": loads(r["applies_to"], {}), "lint_note": r["lint_note"],
            "source": r["source"], "updated_at": r["updated_at"]}

