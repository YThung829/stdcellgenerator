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

The precision gate (KNS P7, docs/flywheel-design.md F3): a model follows a
stored action whether it is right or wrong, so co-occurrence counts are not
enough. An action entry (``pb-*``) keeps ``fired`` (its counted observations
plus precision-probe trials, ``cellgen_platform.precision``) and ``correct``
(helpful observations plus probe successes); it is promoted, and shown as
VERIFIED, only with ``fired >= min_support`` and a 95% Wilson lower bound on
``correct / fired`` of at least ``min_precision``. Briefings rank by that
bound, then by support (ranking by support alone did worse than random).
Free-text insights (``in-*``) are never VERIFIED: they are shown, at most two,
as UNPROVEN.

Attribution (KNS P6, F4): every id a briefing shows is written to
``brief_log``; when the episode closes, the ids its operator cited are marked.
Data class (F12): an entry with evidence from a confidential episode is
``confidential`` and never reaches a ``cloud_model`` operator, and neither do
cases or wiki pages of confidential episodes.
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

CITE_RE = re.compile(r"\b((?:pb|in)-\d{4})\b")     # cited with or without brackets
EP_RE = re.compile(r"\bep_[0-9a-f]{10}\b")
CLOUD_OPERATORS = ("cloud_model",)                  # operators that must never see confidential data
CONFIDENTIAL, GENERAL = "confidential", "general"

SCHEMA = """
CREATE TABLE IF NOT EXISTS brief_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    episode_id  TEXT NOT NULL,
    turn        INTEGER,
    entry_id    TEXT NOT NULL,              -- pb-/in- id, or a case's episode id
    kind        TEXT NOT NULL,              -- verified | avoid | unproven | case | not_briefed
    operator    TEXT,
    cited       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS brief_log_episode ON brief_log(episode_id);
CREATE INDEX IF NOT EXISTS brief_log_entry ON brief_log(entry_id);
CREATE TABLE IF NOT EXISTS precision_probes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id      TEXT NOT NULL,
    episode_id    TEXT NOT NULL,            -- the episode the replayed state was recorded in
    state_seq     INTEGER NOT NULL,         -- the solve whose resulting state was replayed
    probe_episode TEXT,                     -- the probe's own episode (tags probe, probe:<entry>)
    outcome       TEXT NOT NULL,            -- helpful | harmful | neutral (trials), noop | error | void (not counted)
    score_before  REAL,
    score_after   REAL,
    status_before TEXT,
    status_after  TEXT,
    detail        TEXT NOT NULL DEFAULT '{}',
    run_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS precision_probes_entry ON precision_probes(entry_id);
CREATE TABLE IF NOT EXISTS knowledge_meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
"""
PLAYBOOK_COLUMNS = (("fired", "INTEGER NOT NULL DEFAULT 0"), ("correct", "INTEGER NOT NULL DEFAULT 0"),
                    ("precision_lb", "REAL NOT NULL DEFAULT 0"),
                    ("data_class", f"TEXT NOT NULL DEFAULT '{GENERAL}'"), ("probed_at", "REAL"),
                    ("verified", "INTEGER NOT NULL DEFAULT 0"))


def wilson_lower(k: int, n: int, z: float = 1.96) -> float:
    """95% Wilson score lower bound on a proportion k/n (0 when n is 0); KNS ``passes_precision``."""
    if not n:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    return max(0.0, (p + z * z / (2 * n) - z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d)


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
    if delta.get("unrouted"):
        # Half of a two-stage solve: only the routing step can tell. Counting "no wires yet" as a
        # failed check taught the agent to AVOID solve_placement_only.
        return "baseline"
    if verifier and verifier.get("pass") is False:
        return "harmful"
    if delta.get("feasibility_gained") or delta.get("verified_gained"):
        return "helpful"           # no layout that passed before, a verified one now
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
                 gated: bool = True, precision_gate: bool = True, min_support: int = 5,
                 min_precision: float = 0.8, lower_bound: bool = True):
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
        # KNS P7 precision gate (applies only when gated): settings PRECISION_*.
        self.precision_gate = precision_gate
        self.min_support = min_support
        self.min_precision = min_precision
        self.lower_bound = lower_bound
        self.service = None  # set by the platform; reflect_pending reads full episodes through it
        self._ensure_schema()

    # ------------------------------------------------------- precision gate
    def _ensure_schema(self) -> None:
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                self.db.execute(stmt)
        have = {r["name"] for r in self.db.query("PRAGMA table_info(playbook)")}
        for name, decl in PLAYBOOK_COLUMNS:
            if name not in have:
                try:
                    self.db.execute(f"ALTER TABLE playbook ADD COLUMN {name} {decl}")
                except Exception as exc:  # another process added it first
                    if "duplicate column" not in str(exc):
                        raise

    @property
    def gate_on(self) -> bool:
        """The precision gate is in force (never in the ungated ablation)."""
        return bool(self.gated and self.precision_gate)

    def configure_gate(self, settings) -> None:
        """Take PRECISION_* from the platform settings; recount when they changed since last time."""
        self.precision_gate = bool(getattr(settings, "precision_gate", self.precision_gate))
        self.min_support = int(getattr(settings, "precision_min_support", self.min_support))
        self.min_precision = float(getattr(settings, "precision_min", self.min_precision))
        self.lower_bound = bool(getattr(settings, "precision_lower_bound", self.lower_bound))
        cfg = dumps(self.gate_info())
        row = self.db.one("SELECT value FROM knowledge_meta WHERE key='gate'")
        healed = self._heal()           # cheap; keeps invariants 2 and 5 true from startup on
        if row is None or row["value"] != cfg or healed["counts_dropped"] or healed["entries"]:
            self.recompute_precision()
            self.db.execute("INSERT OR REPLACE INTO knowledge_meta (key, value) VALUES ('gate', ?)", (cfg,))

    def gate_info(self) -> dict:
        return {"on": self.gate_on, "min_support": self.min_support, "min_precision": self.min_precision,
                "lower_bound": self.lower_bound, "threshold": self.threshold}

    def _bound(self, r: dict) -> float:
        if self.lower_bound:
            return float(r.get("precision_lb") or 0.0)
        return r["correct"] / r["fired"] if r.get("fired") else 0.0

    def _passes_gate(self, r: dict) -> bool:
        return (r.get("fired") or 0) >= self.min_support and self._bound(r) >= self.min_precision - 1e-12

    def _is_verified(self, r: dict) -> bool:
        """VERIFIED is earned: active, and (gate on) an action past the precision gate."""
        if r["status"] != "active":
            return False
        if self.gate_on:
            return bool(r["action"]) and self._passes_gate(r)
        return r["helpful"] >= self.threshold

    def _status_for(self, r: dict) -> str:
        if r["status"] == "retired":
            return "retired"
        h, x = r["helpful"], r["harmful"]
        if self.gate_on and r["action"]:
            # KNS P7: an action is promoted only once its precision is measured and high enough.
            if (r.get("correct") or 0) >= self.threshold and self._passes_gate(r):
                return "active"
        elif h >= self.threshold and h > x:
            return "active"
        if x >= self.threshold and x > 2 * h:
            return "avoid"
        if not self.gated and r["action"] is None:
            return "active"  # ungated ablation: an insight is live from the start
        return "candidate"

    def _data_class(self, r: dict) -> str:
        """Confidential when any episode behind the entry (evidence, log, probes) is confidential."""
        eps = {ev.get("episode") for ev in loads(r["evidence"], []) or [] if isinstance(ev, dict)}
        eps |= {x["episode_id"] for x in self.db.query(
            "SELECT DISTINCT episode_id FROM playbook_log WHERE entry_id=? AND episode_id IS NOT NULL", (r["id"],))}
        for x in self.db.query("SELECT episode_id, probe_episode FROM precision_probes WHERE entry_id=?", (r["id"],)):
            eps |= {x["episode_id"], x["probe_episode"]}
        eps = sorted(e for e in eps if e)
        for i in range(0, len(eps), 500):
            chunk = eps[i:i + 500]
            if self.db.one(f"SELECT 1 FROM episodes WHERE confidential=1 AND id IN ({','.join('?' * len(chunk))})"
                           " LIMIT 1", chunk):
                return CONFIDENTIAL
        return GENERAL

    def _refresh(self, pid: str, reason: str = "count", *, keep_status: bool = False,
                 record: bool = True) -> dict | None:
        """Recompute fired / correct / precision_lb / data_class, then status and verified."""
        r = self.db.one("SELECT * FROM playbook WHERE id=?", (pid,))
        if r is None:
            return None
        was_verified = bool(r.get("verified"))
        p = self.db.one("SELECT COUNT(*) AS n, COALESCE(SUM(outcome='helpful'), 0) AS k FROM precision_probes"
                        " WHERE entry_id=? AND outcome IN ('helpful','harmful','neutral')", (pid,))
        r["fired"] = r["helpful"] + r["harmful"] + r["neutral"] + int(p["n"] or 0)
        r["correct"] = r["helpful"] + int(p["k"] or 0)
        r["precision_lb"] = round(wilson_lower(r["correct"], r["fired"]), 4)
        r["data_class"] = self._data_class(r)
        if not keep_status:
            new = self._status_for(r)
            if new != r["status"]:
                self.db.execute("UPDATE playbook SET status=? WHERE id=?", (new, pid))
                self._log(pid, "STATUS", {"from": r["status"], "to": new}, None)
                r["status"] = new
        r["verified"] = int(self._is_verified(r))
        self.db.execute("UPDATE playbook SET fired=?, correct=?, precision_lb=?, data_class=?, verified=? WHERE id=?",
                        (r["fired"], r["correct"], r["precision_lb"], r["data_class"], r["verified"], pid))
        if record and bool(r["verified"]) != was_verified:
            self._record_promotion(r, "promoted" if r["verified"] else "demoted", reason)
        return r

    def _record_promotion(self, r: dict, decision: str, reason: str) -> None:
        from cellgen_platform import promotions
        bar = f"{self.min_precision:.2f}"
        why = (f"精確度下界 {r['precision_lb']:.2f}（{r['fired']} 次中 {r['correct']} 次對），"
               f"門檻：至少 {self.min_support} 次、下界 ≥ {bar}；狀態 {r['status']}；觸發：{reason}")
        metrics = {"fired": r["fired"], "correct": r["correct"], "precision_lb": r["precision_lb"],
                   "status": r["status"], "data_class": r["data_class"], **self.gate_info()}
        for attempt in (0, 1):
            try:
                promotions.record(self.db, "knowledge", r["id"], decision, why, metrics)
                return
            except Exception as exc:
                if attempt or "no such table" not in str(exc):
                    logger.warning(f"promotion record for {r['id']} failed: {exc}")
                    return
                for stmt in promotions.SCHEMA.split(";"):  # its table cache can be stale; create it here
                    if stmt.strip():
                        self.db.execute(stmt)

    def recompute_precision(self, record: bool = True) -> dict:
        """Recompute fired, correct, precision_lb, data_class (and status, verified) for every entry,
        after bringing the stored counts back to invariants 2 and 5 (``_heal``)."""
        healed = self._heal()
        for row in self.db.query("SELECT id FROM playbook ORDER BY id"):
            self._refresh(row["id"], reason="recompute", record=record)
        rows = self.db.query("SELECT status, verified, data_class FROM playbook WHERE action IS NOT NULL")
        return {"action_entries": len(rows), "verified": sum(1 for r in rows if r["verified"]),
                "active": sum(1 for r in rows if r["status"] == "active"),
                "confidential": sum(1 for r in rows if r["data_class"] == CONFIDENTIAL), "gate": self.gate_info(),
                "healed": healed}

    def _heal(self) -> dict:
        """Drop what the counts must not hold: cases and counts of test-split episodes (moved to
        test after they were ingested), and repeated counts of one entry in one episode (counted
        before ``_count`` kept to once per episode). Each dropped count is logged as UNCOUNT."""
        test = {r["id"] for r in self.db.query("SELECT id FROM episodes WHERE split='test'")}
        cases = 0
        if test:
            cases = self.db.execute("DELETE FROM cases WHERE episode_id IN"
                                    " (SELECT id FROM episodes WHERE split='test')").rowcount or 0
        merged = set()                         # refine() folded these counts together: leave them be
        for r in self.db.query("SELECT entry_id, detail FROM playbook_log WHERE op='MERGE'"):
            merged |= {r["entry_id"], (loads(r["detail"], {}) or {}).get("into")}
        seen, drop = set(), []
        for r in self.db.query("SELECT id, entry_id, episode_id, detail FROM playbook_log WHERE op='COUNT' ORDER BY id"):
            if r["entry_id"] in merged:
                continue
            d = loads(r["detail"], {}) or {}
            key = (r["entry_id"], r["episode_id"], d.get("source") or "solve")
            if r["episode_id"] in test:
                drop.append((r, d, "test split"))
            elif r["episode_id"] and key in seen:
                drop.append((r, d, "repeat in one episode"))
            else:
                seen.add(key)
        touched = set()
        for r, d, why in drop:
            pid, eid = r["entry_id"], r["episode_id"]
            col = {"helpful": "helpful", "harmful": "harmful"}.get(d.get("verdict"), "neutral")
            row = self.db.one("SELECT evidence FROM playbook WHERE id=?", (pid,))
            if row is not None:
                ev = loads(row["evidence"], []) or []
                for i in range(len(ev) - 1, -1, -1):
                    x = ev[i]
                    if (isinstance(x, dict) and x.get("episode") == eid and x.get("seq") == d.get("seq")
                            and (x.get("source") or "solve") == (d.get("source") or "solve")):
                        del ev[i]
                        break
                self.db.execute(f"UPDATE playbook SET {col}=MAX(0, {col}-1), evidence=? WHERE id=?", (dumps(ev), pid))
                touched.add(pid)
            self.db.execute("DELETE FROM playbook_log WHERE id=?", (r["id"],))
            self._log(pid, "UNCOUNT", {"why": why, **d}, eid)
        if test:                               # evidence of test episodes with no COUNT row behind it
            for row in self.db.query("SELECT id, evidence FROM playbook"):
                ev = loads(row["evidence"], []) or []
                kept = [x for x in ev if not (isinstance(x, dict) and x.get("episode") in test)]
                if len(kept) != len(ev):
                    self.db.execute("UPDATE playbook SET evidence=? WHERE id=?", (dumps(kept), row["id"]))
                    touched.add(row["id"])
        return {"cases_dropped": cases, "counts_dropped": len(drop), "entries": sorted(touched)}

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
        if "probe" in ep.get("tags", []):
            # A precision probe is already counted as a trial (precision_probes), not as an observation.
            return {"skipped": "probe"}
        # Attribution is measurement, not learning: marked on every split.
        cited = self.mark_citations(ep)
        if ep.get("split") == "test":
            # Held-out evaluation episodes must not teach the brain the exam (nor stay a case,
            # if the episode was moved to test after it was ingested).
            self.db.execute("DELETE FROM cases WHERE episode_id=?", (episode_id,))
            return {"skipped": "test split", "cited": cited}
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
        out = {"episode": episode_id, "ops": dict(ops), "cited": cited}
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
        if not self._count(row["id"], verdict, episode_id, ev["seq"]):
            op = "repeat"      # already counted in this episode (invariant 5: once per episode)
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
        """Status from the counts (and, for actions, the precision gate); see ``_status_for``."""
        self._refresh(pid)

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

    # ----------------------------------------------------------- attribution
    def _log_brief(self, episode_id: str, turn: int | None, shown: list[tuple[str, str]],
                   operator: str) -> None:
        """Record what a briefing showed (KNS P6); one row per (episode, turn, id, kind)."""
        if not shown:
            return
        with self.db.transaction() as db:
            for entry_id, kind in shown:
                if db.one("SELECT 1 FROM brief_log WHERE episode_id=? AND turn IS ? AND entry_id=? AND kind=?",
                          (episode_id, turn, entry_id, kind)):
                    continue
                db.execute("INSERT INTO brief_log (ts, episode_id, turn, entry_id, kind, operator) VALUES (?,?,?,?,?,?)",
                           (now(), episode_id, turn, entry_id, kind, operator))

    def mark_citations(self, ep: dict) -> list[str]:
        """Set ``cited`` on the ids this episode's operator named: in its replies, its tool-call
        arguments, and its action notes and parameters (qwen3 acts through tool calls with empty text)."""
        eid = ep["id"]
        texts = []
        for m in ep.get("messages") or []:
            if m.get("role") == "assistant":
                texts.append(m.get("content") or "")
                if m.get("tool_calls"):
                    texts.append(dumps(m["tool_calls"]))
        for e in ep.get("events") or []:
            texts.append(e.get("note") or "")
            if e.get("params"):
                texts.append(dumps(e["params"]))
        blob = "\n".join(texts)
        ids = set(CITE_RE.findall(blob))
        cases = set(EP_RE.findall(blob)) - {eid}
        shown = {r["entry_id"] for r in self.db.query("SELECT DISTINCT entry_id FROM brief_log WHERE episode_id=?",
                                                      (eid,))}
        hit = sorted((ids | cases) & shown)
        known = {r["id"] for r in self.db.query("SELECT id FROM playbook")}
        with self.db.transaction() as db:
            for pid in hit:
                db.execute("UPDATE brief_log SET cited=1 WHERE episode_id=? AND entry_id=?", (eid, pid))
            # Cited without having been briefed (found through query_knowledge, say): still attribution.
            for pid in sorted((ids - shown) & known):
                db.execute("INSERT INTO brief_log (ts, episode_id, turn, entry_id, kind, operator, cited)"
                           " VALUES (?,?,?,?,?,?,1)", (now(), eid, None, pid, "not_briefed", ep.get("operator")))
        return sorted(set(hit) | (ids & known))

    def attribution(self, entry_id: str | None = None, episode_id: str | None = None, limit: int = 500) -> dict:
        """Rows of ``brief_log`` and, per id, how often it was shown, cited and how those episodes ended."""
        cond, args = [], []
        if entry_id:
            cond.append("b.entry_id=?")
            args.append(entry_id)
        if episode_id:
            cond.append("b.episode_id=?")
            args.append(episode_id)
        where = f"WHERE {' AND '.join(cond)}" if cond else ""
        rows = self.db.query(
            "SELECT b.id, b.ts, b.episode_id, b.turn, b.entry_id, b.kind, b.operator, b.cited,"
            " e.status AS episode_status FROM brief_log b LEFT JOIN episodes e ON e.id=b.episode_id"
            f" {where} ORDER BY b.id DESC LIMIT ?", (*args, int(limit)))
        for r in rows:
            r["cited"] = bool(r["cited"])
        agg = self.db.query(
            "SELECT b.entry_id,"
            " SUM(b.kind != 'not_briefed') AS shown,"
            " COUNT(DISTINCT CASE WHEN b.kind != 'not_briefed' THEN b.episode_id END) AS episodes,"
            " COUNT(DISTINCT CASE WHEN b.cited THEN b.episode_id END) AS cited,"
            " COUNT(DISTINCT CASE WHEN b.kind != 'not_briefed' AND e.status != 'open' THEN b.episode_id END) AS closed,"
            " COUNT(DISTINCT CASE WHEN b.kind != 'not_briefed' AND e.status = 'success' THEN b.episode_id END) AS won"
            f" FROM brief_log b LEFT JOIN episodes e ON e.id=b.episode_id {where} GROUP BY b.entry_id", args)
        summary = {a["entry_id"]: {"shown": int(a["shown"] or 0), "cited": a["cited"], "episodes": a["episodes"],
                                   "success_when_shown": round(a["won"] / a["closed"], 3) if a["closed"] else None}
                   for a in agg}
        return {"rows": rows, "summary": summary}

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

        added, merged, actions = [], [], []
        insight = str(reflection.get("key_insight") or "").strip()
        if insight and insight.lower() not in ("none", "n/a"):
            ops = self._curate(reflection, ep)
            for op in ops:
                if op.get("action"):
                    # It names a concrete, valid action: action memory, which earns its status
                    # through counts and the precision gate like any pb- entry.
                    res = self._add_action_entry(op["conditions"], op["action"], op["content"], eid)
                    actions.append(res["id"])
                else:
                    res = self._add_insight(op["conditions"], op["content"], eid)
                (added if res["op"] == "add" else merged).append(res["id"])
        self._log("-", "REFLECTED", {"rounds": rounds, "tagged": tagged, "ignored": ignored,
                                     "added": added, "merged": merged, "actions": actions}, eid)
        if added:
            self.refine()
            self.reindex()
        return {"rounds": rounds, "tagged": tagged, "ignored": ignored, "added": added, "merged": merged,
                "actions": actions}

    def _curate(self, reflection: dict, ep: dict) -> list[dict]:
        st = ep.get("state") or {}
        tags = condition_tags(st.get("features") or {})
        related = [r for r in self.db.query("SELECT * FROM playbook WHERE status != 'retired'")
                   if set(loads(r["conditions"], [])) & set(tags) or not loads(r["conditions"], [])][:20]
        existing = "\n".join(f"[{r['id']}] when {r['condition'] or 'any state'}: {r['advice']}"
                             for r in related) or "(none)"
        vocab = "\n".join(f"  {k}: {v}" for k, v in TAG_TEXT.items())
        reply = R.parse_json(self.llm(R.CURATOR_PROMPT.format(
            vocabulary=vocab, reflection=json.dumps(reflection, ensure_ascii=False), existing=existing,
            actions=R.action_menu(A.REGISTRY))))
        ops = []
        for op in (reply or {}).get("operations") or []:
            if not isinstance(op, dict) or op.get("type") != "ADD":
                continue
            content = re.sub(r"\s+", " ", str(op.get("content") or "")).strip()[:300]
            conds = [c for c in op.get("conditions") or [] if c in TAG_TEXT]
            if len(content) < 12:
                continue
            ops.append({"conditions": sorted(set(conds)), "content": content,
                        "action": self._curator_action(op.get("action"))})
        return ops[:2]

    @staticmethod
    def _curator_action(spec) -> dict | None:
        """A curator-named action, validated against the registry and the action's params model."""
        if not isinstance(spec, dict):
            return None
        name = str(spec.get("name") or "").strip()
        adef = A.REGISTRY.get(name)
        if adef is None or adef.readonly or name in R.NOT_MEMORABLE:
            return None
        params = spec.get("params") or {}
        if not isinstance(params, dict):
            return None
        try:
            parsed = adef.params(**params)
        except Exception:
            return None
        clean = json.loads(parsed.model_dump_json())   # what an executed event would record
        return {"name": name, "params": clean, "key": action_key(name, clean)}

    def _add_action_entry(self, conditions: list[str], act: dict, content: str, episode_id: str | None) -> dict:
        """Create (or find) the pb- entry for a curator-named action under ``conditions``."""
        order = {t: i for i, t in enumerate(TAG_TEXT)}
        conds = sorted(set(conditions), key=lambda t: order.get(t, len(order)))  # condition_tags' own order
        ckey = " & ".join(conds)
        row = self.db.one("SELECT id FROM playbook WHERE condition=? AND action=?", (ckey, act["key"]))
        if row is not None:
            self._log(row["id"], "CURATOR", {"content": content, "action": act["key"]}, episode_id)
            return {"id": row["id"], "op": "merge"}
        pid = self._next_id()
        self.db.execute(
            "INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, conditions,"
            " evidence, applies_to, source, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, now(), now(), ckey, content, act["key"], dumps(conds), dumps([]),
             dumps({"engine": self.engine_version}), "curator", "candidate"))
        self._log(pid, "ADD", {"condition": ckey, "action": act["key"], "content": content, "by": "curator"},
                  episode_id)
        self._refresh(pid, reason="curator")
        return {"id": pid, "op": "add"}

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

    def _counted(self, pid: str, episode_id: str | None, source: str) -> bool:
        if not episode_id:
            return False
        return any((loads(r["detail"], {}) or {}).get("source", "solve") == source for r in self.db.query(
            "SELECT detail FROM playbook_log WHERE entry_id=? AND episode_id=? AND op='COUNT'", (pid, episode_id)))

    def _count(self, pid: str, verdict: str, episode_id: str, seq, source: str = "solve") -> bool:
        """One COUNT per (entry, episode, source): an episode that repeats a step is one observation."""
        if self._counted(pid, episode_id, source):
            return False
        row = self.db.one("SELECT * FROM playbook WHERE id=?", (pid,))
        column = {"helpful": "helpful", "harmful": "harmful"}.get(verdict, "neutral")
        evidence = loads(row["evidence"], [])
        evidence.append({"episode": episode_id, "seq": seq, "verdict": verdict, "source": source})
        self.db.execute(f"UPDATE playbook SET {column}={column}+1, evidence=?, updated_at=? WHERE id=?",
                        (dumps(evidence[-200:]), now(), pid))
        self._log(pid, "COUNT", {"verdict": verdict, "seq": seq, "source": source}, episode_id)
        self._promote(pid)
        return True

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
                    self._refresh(drop["id"], reason="merge")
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
                             " AND tags NOT LIKE '%replay%' AND tags NOT LIKE '%\"probe\"%' ORDER BY created_at")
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

    def reflect_pending(self, llm, limit: int = 10, *, service=None,
                        include_confidential: bool | None = None) -> dict:
        """Reflect the closed train episodes nobody has reflected yet (newest first).

        "Reflected" is the ``REFLECTED`` row ``reflect`` writes to ``playbook_log``; an
        episode whose reflection raised (model down) has none and is tried again next time.
        A no-op without a model. Confidential episodes go only to a local model."""
        if llm is None:
            return {"skipped": "no reflector model", "reflected": 0}
        service = service or self.service
        if service is None:
            return {"skipped": "no service", "reflected": 0}
        fn = getattr(llm, "complete", None) or llm
        if include_confidential is None:
            include_confidential = _is_local_model(llm)
        rows = self.db.query(
            "SELECT e.id, e.confidential, e.tags FROM episodes e WHERE e.status != 'open' AND e.split='train'"
            " AND NOT EXISTS (SELECT 1 FROM playbook_log l WHERE l.op='REFLECTED' AND l.episode_id=e.id)"
            " ORDER BY e.created_at DESC")
        rows = [r for r in rows if not ({"replay", "probe"} & set(loads(r["tags"], []) or []))
                and (include_confidential or not r["confidential"])]
        todo = rows[:max(0, int(limit))]
        totals = Counter()
        old, self.llm = self.llm, fn
        failures = 0
        try:
            for r in todo:
                try:
                    out = self.reflect(service.episode(r["id"], full=True))
                except Exception as exc:
                    logger.warning(f"reflection of {r['id']} failed: {exc}")
                    totals["errors"] += 1
                    failures += 1
                    if failures >= 2:      # the model is probably down: stop, retry next time
                        break
                    continue
                failures = 0
                totals["reflected"] += 1
                totals["added"] += len(out.get("added", []))
                totals["actions"] += len(out.get("actions", []))
                totals["tagged"] += len(out.get("tagged", []))
                totals["errors"] += "error" in out
        finally:
            self.llm = old
        return {"reflected": totals["reflected"], "added": totals["added"], "actions": totals["actions"],
                "tagged": totals["tagged"], "errors": totals["errors"],
                "pending": max(0, len(rows) - totals["reflected"])}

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
    def query(self, text: str, limit: int = 6, state: dict | None = None, *,
              operator: str = "local_model", episode_id: str | None = None) -> dict:
        """Search for an operator. Confidential data (cases, pages naming confidential episodes,
        free text learned from them) only inside a confidential ``episode_id``, never for a cloud
        operator; confidential action entries never for a cloud operator."""
        secret_ok = self._secret_ok(operator, episode_id)
        hits = self._text_search(text, limit if secret_ok else limit * 3)
        if not secret_ok:
            hits = self._safe_hits(hits, operator)[:limit]
        out = {"query": text, "hits": hits}
        if state is not None:
            tags = condition_tags(state.get("features", {}))
            out["state_condition"] = tags
            out["playbook"] = self.matching_playbook(tags, limit, operator=operator, secret_ok=secret_ok)
            out["similar_cases"] = self.similar_cases(state.get("vector"), limit=3, operator=operator,
                                                      secret_ok=secret_ok)
        return out

    def _secret_episodes(self) -> set[str]:
        return {r["id"] for r in self.db.query("SELECT id FROM episodes WHERE confidential=1")}

    def _secret_ok(self, operator: str, episode_id: str | None) -> bool:
        """Confidential cases and texts may be shown only inside a confidential episode (whose
        messages stay confidential), and never to a cloud operator."""
        if operator in CLOUD_OPERATORS or not episode_id:
            return False
        r = self.db.one("SELECT confidential FROM episodes WHERE id=?", (episode_id,))
        return bool(r and r["confidential"])

    @staticmethod
    def _visible(r: dict, operator: str, secret_ok: bool) -> bool:
        if (r.get("data_class") or GENERAL) != CONFIDENTIAL or secret_ok:
            return True
        if operator in CLOUD_OPERATORS:
            return False
        return bool(r.get("action"))   # a generic action key carries no design data; free text may

    def _safe_hits(self, hits: list[dict], operator: str) -> list[dict]:
        """Text hits outside a confidential episode: no page naming a confidential episode, no free
        text learned from one, and for a cloud operator no confidential entry at all."""
        secret_eps = self._secret_episodes()
        secret_pb = {r["id"]: r for r in self.db.query("SELECT id, action, data_class FROM playbook WHERE data_class=?",
                                                       (CONFIDENTIAL,))}
        out = []
        for h in hits:
            if h.get("kind") == "playbook" and h.get("doc_id") in secret_pb \
                    and not self._visible(secret_pb[h["doc_id"]], operator, False):
                continue
            named = set(EP_RE.findall(" ".join(str(h.get(k) or "") for k in ("doc_id", "title", "snippet"))))
            if named & secret_eps:
                continue
            if str(h.get("doc_id") or "").startswith("cases/") and secret_eps:
                body = self.db.one("SELECT body FROM knowledge_fts WHERE doc_id=?", (h["doc_id"],))
                if body and set(EP_RE.findall(body["body"] or "")) & secret_eps:
                    continue
            out.append(h)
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

    def matching_playbook(self, tags: list[str], limit: int = 6, include_candidates: bool = False, *,
                          operator: str = "local_model", secret_ok: bool = False) -> list[dict]:
        """Entries whose condition holds in ``tags``. With the precision gate on they are ranked by
        the precision lower bound, then by support (KNS: ranking by support alone is worse than
        random); otherwise by condition specificity, then smoothed success rate."""
        rows = self.db.query("SELECT * FROM playbook WHERE status IN ('active','avoid'"
                             + (",'candidate'" if include_candidates else "") + ")")
        rows = [r for r in rows if self._visible(r, operator, secret_ok)]
        tagset = set(tags)
        scored = []
        for r in rows:
            cond = set(loads(r["conditions"], []))
            if not cond <= tagset:
                continue
            total = r["helpful"] + r["harmful"] + r["neutral"]
            rate = (r["helpful"] + 1) / (total + 2)
            if self.gate_on:
                key = (-float(r.get("precision_lb") or 0.0), -int(r.get("fired") or 0), -len(cond), r["id"])
            else:
                key = (-len(cond), -rate)
            scored.append((key, r))
        scored.sort(key=lambda s: s[0])
        return [self._view(r) for _, r in scored[:limit]]

    def similar_cases(self, vector: list[float] | None, limit: int = 3, *,
                      operator: str = "local_model", secret_ok: bool = False) -> list[dict]:
        """Nearest cases. A confidential episode's case only with ``secret_ok`` (the asking episode
        is itself confidential, see ``_secret_ok``): briefings end up in messages and SFT exports."""
        if not vector:
            return []
        rows = self.db.query("SELECT * FROM cases")
        if not secret_ok or operator in CLOUD_OPERATORS:
            secret = self._secret_episodes()
            rows = [r for r in rows if r["episode_id"] not in secret]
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

    def context_for_agent(self, state: dict, limit: int = 5, *, episode_id: str | None = None,
                          turn: int | None = None, operator: str = "local_model") -> str:
        """The explicit-brain section of the local agent's prompt.

        With ``episode_id`` the ids shown are recorded for attribution (KNS P6). Data class
        (F12): a cloud operator gets nothing confidential; anyone else gets confidential cases
        and free-text insights only inside a confidential episode, because a briefing ends up
        in the episode's messages and from there in SFT exports."""
        tags = condition_tags(state.get("features", {}))
        secret_ok = self._secret_ok(operator, episode_id)
        lines = [f"State condition: {', '.join(TAG_TEXT.get(t, t) for t in tags)}"]
        pb = self.matching_playbook(tags, 10**6, operator=operator, secret_ok=secret_ok)
        # "VERIFIED" is earned, never given by status alone: by verified solves
        # (an ungated store marks insights active with no evidence behind them)
        # and, with the precision gate, by a measured precision (KNS P7: the
        # model follows a stored action whether it is right or wrong).
        proven = [e for e in pb if e["status"] == "avoid" or e["verified"]][:limit]
        if proven:
            lines.append("Playbook for this condition:")
            for e in proven:
                what = e["action"] or e["advice"]
                counts = f"helped {e['helpful']}x, hurt {e['harmful']}x"
                if e["status"] == "avoid":
                    lines.append(f"  [{e['id']}] AVOID {what} -- {counts}")
                elif self.gate_on:
                    lines.append(f"  [{e['id']}] VERIFIED, DO {what} -- precision ≥ {e['precision_lb']:.2f} "
                                 f"over {e['fired']} trials ({counts})")
                else:
                    lines.append(f"  [{e['id']}] VERIFIED, DO {what} -- {counts}")
        else:
            lines.append("Playbook: no verified strategy for this condition yet; explore.")
        # A new insight is unproven until episodes that used it verify better
        # layouts; show a couple so they can earn (or lose) that evidence.
        # Picked from insights alone: action entries used to fill the top-N and
        # crowd every insight out, so none was ever shown or tested. (Unverified
        # action entries are not shown at all: they earn precision through counts
        # and replay probes, cellgen_platform.precision.)
        shown = {e["id"] for e in proven}
        fresh = [e for e in self.matching_playbook(tags, 10**6, include_candidates=True, operator=operator,
                                                   secret_ok=secret_ok)
                 if e["kind"] == "insight" and e["id"] not in shown and e["status"] != "avoid"][:2]
        for e in fresh:
            lines.append(f"  [{e['id']}] UNPROVEN insight (cite this id in your note if you try it): {e['advice']}")
        cases = self.similar_cases(state.get("vector"), 2, operator=operator, secret_ok=secret_ok)
        for c in cases:
            lines.append(f"Similar case {c['episode_id']} ({c['cell']}, {c['outcome']}, improvement "
                         f"{c['improvement']}): {' -> '.join(c['actions'][:6])}")
        if episode_id:
            self._log_brief(episode_id, turn,
                            [(e["id"], "avoid" if e["status"] == "avoid" else "verified") for e in proven]
                            + [(e["id"], "unproven") for e in fresh]
                            + [(c["episode_id"], "case") for c in cases], operator)
        return "\n".join(lines)

    # ------------------------------------------------------------------ lint
    def lint(self, service) -> dict:
        """Recount every entry from the episode database and flag what is off."""
        recount: dict[tuple, Counter] = {}
        closed = self.db.query("SELECT id FROM episodes WHERE status != 'open' AND tags NOT LIKE '%replay%'"
                               " AND tags NOT LIKE '%\"probe\"%' AND split != 'test'")
        for row in closed:
            ep = service.episode(row["id"], full=True)
            netlist = service._netlist_stats(ep["initial_config"])
            cfg = ep["initial_config"]
            prev_named = None
            seen: set[tuple] = set()          # once per episode, as _count does
            for ev in ep["events"]:
                res = ev.get("result")
                adef = A.REGISTRY.get(ev["action"] or "")
                if ev["kind"] == "action" and adef and adef.solves and res:
                    before = prev_named if prev_named is not None else F.featurize(cfg, None, netlist)[1]
                    verdict = classify(res.get("delta") or {}, res.get("verifier") or {})
                    if verdict != "baseline":
                        akey, _ = self._attributed_action(ev, ep["events"])
                        key = (" & ".join(condition_tags(before)), akey)
                        if key not in seen:
                            seen.add(key)
                            recount.setdefault(key, Counter())[verdict] += 1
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
        self._refresh(pid, reason=f"edit by {editor}", keep_status=True)
        self.reindex()
        return self._view(self.db.one("SELECT * FROM playbook WHERE id=?", (pid,)))

    def playbook(self) -> list[dict]:
        return [self._view(r) for r in self.db.query("SELECT * FROM playbook ORDER BY id")]

    def _view(self, r: dict) -> dict:
        """The API view of an entry, with ``verified`` judged under the current gate settings."""
        v = _pb_view(r)
        v["verified"] = self._is_verified(r)
        return v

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
    fired = int(r.get("fired") if r.get("fired") is not None else total)
    correct = int(r.get("correct") if r.get("correct") is not None else r["helpful"])
    return {"id": r["id"], "kind": "action" if r["action"] else "insight", "condition": r["condition"],
            "condition_text": [TAG_TEXT.get(t, t) for t in tags], "action": r["action"],
            "advice": r["advice"], "helpful": r["helpful"], "harmful": r["harmful"], "neutral": r["neutral"],
            "success_rate": round((r["helpful"]) / total, 3) if total else None,
            "status": r["status"], "evidence": loads(r["evidence"], [])[-20:],
            "applies_to": loads(r["applies_to"], {}), "lint_note": r["lint_note"],
            "source": r["source"], "updated_at": r["updated_at"],
            # precision gate (KNS P7) and data class (F12)
            "fired": fired, "correct": correct,
            "precision": round(correct / fired, 3) if fired else None,
            "precision_lb": round(float(r.get("precision_lb") or 0.0), 3),
            "verified": bool(r.get("verified")), "data_class": r.get("data_class") or GENERAL,
            "probed_at": r.get("probed_at")}


def _is_local_model(llm) -> bool:
    """A model served on this machine (Ollama): it may read confidential episodes."""
    owner = getattr(llm, "__self__", llm)
    url = str(getattr(owner, "base_url", "") or getattr(owner, "ollama_root", "") or "")
    if not url:
        return True          # a plain callable (scripted, or wired by the platform to the local model)
    return any(h in url for h in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0"))

