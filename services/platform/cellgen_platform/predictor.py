"""Implicit brain #1: the action-effect predictor (a learned Q-function).

    (state features, action, parameters)  ->  P(still feasible), expected relative Δobjective

Every solving step in the episode database is a training sample, including
the failures (which is where P(feasible) learns anything). The model is
scikit-learn gradient boosting -- small, fast, CPU-only -- and is versioned:
each training run writes ``models/predictor-v<N>.joblib`` and a row in
``predictor_versions``.

Promotion gate (docs/flywheel-design.md F5): a training run makes a
*candidate*. The candidate and the *active* version are scored on the same
held-out episodes -- about 20% of the train split, picked by a hash of the
episode id, so an episode held out once is held out forever and no gated
version has ever trained on it -- by pairwise rank accuracy, MAE of the
relative delta and feasibility Brier score. The candidate becomes active only
if it is no worse (rank accuracy >= active - tol and Brier <= active + tol) and
ranks better than a coin toss; otherwise it is *rejected*. An active version
from before the split has seen the exam, so its training data is refit without
the held-out episodes and that model sits the same exam. Inference reads the active version, never merely
the newest one. Every decision lands in the ``promotions`` table.

F6: the rankings an agent is shown are logged (``log_shown``) and later
matched against the move the agent made and what the solver said
(``calibration``).

Below ``min_samples`` the predictor falls back to per-action empirical means,
so it is useful from the first few episodes and never pretends to know more
than the data says (``source`` tells which one answered).
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
from loguru import logger

from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform import promotions
from cellgen_platform.db import Database, dumps, loads, now
from cellgen_platform.knowledge import action_key

ACTION_NAMES = sorted(A.REGISTRY)
PARAM_KEYS = ["metal_cost", "via_cost", "virtual_edge_cost", "count", "value", "window", "n_names", "flip"]
SOLVING = tuple(sorted(n for n, a in A.REGISTRY.items() if a.solves))
STATUSES = ("candidate", "active", "rejected", "retired")
# Held-out samples needed before a version that predates the split is compared like for like.
MIN_COMPARE = 5
# |relative change| below this counts as "no change" when signs are compared.
SIGN_EPS = 1e-3
# Rank accuracy of a coin toss: a candidate below it would mislead, however bad the active one is.
CHANCE = 0.5

# Columns this package adds to db.py's predictor_versions (guarded ALTER TABLE).
_COLUMNS = {"status": "TEXT", "eval": "TEXT", "promoted_at": "REAL", "pool_samples": "INTEGER"}
LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS prediction_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                REAL NOT NULL,
    episode_id        TEXT NOT NULL,
    turn              INTEGER NOT NULL,        -- action events before the brief (LocalAgent.brief)
    seq               INTEGER NOT NULL,        -- last event seq when the ranking was shown
    pos               INTEGER NOT NULL,        -- 0 = the top suggestion
    version           INTEGER,                 -- predictor version, NULL = empirical means only
    source            TEXT NOT NULL DEFAULT '',
    chain             TEXT NOT NULL DEFAULT '',-- as shown to the agent
    action_key        TEXT NOT NULL,           -- canonical chain key, compared with what was done
    predicted         REAL,                    -- expected relative objective change
    p_feasible        REAL,
    score             REAL,
    resolved          INTEGER NOT NULL DEFAULT 0,
    outcome           TEXT,                    -- moved | finished | closed
    taken             INTEGER,                 -- 1 if the next move was this chain
    taken_key         TEXT,                    -- the chain that was actually done
    realized          REAL,                    -- its objective_rel, on the row that was taken
    realized_feasible INTEGER,
    realized_seq      INTEGER,
    UNIQUE (episode_id, seq, pos)
);
CREATE INDEX IF NOT EXISTS prediction_log_pending ON prediction_log(resolved, episode_id);
CREATE INDEX IF NOT EXISTS prediction_log_version ON prediction_log(version)
"""


def encode_action(chain: list[tuple[str, dict]]) -> list[float]:
    """One-hot over action names (summed over the chain) plus numeric params."""
    onehot = [0.0] * len(ACTION_NAMES)
    params = {k: 0.0 for k in PARAM_KEYS}
    for name, p in chain:
        if name in ACTION_NAMES:
            onehot[ACTION_NAMES.index(name)] += 1.0
        for k in ("metal_cost", "via_cost", "virtual_edge_cost", "count"):
            if p.get(k) is not None:
                params[k] = float(p[k])
        if "value" in p:
            v = p["value"]
            params["value"] = float(v) if isinstance(v, (int, float, bool)) else 0.0
        if "x_min" in p and "x_max" in p:
            params["window"] = float(p["x_max"]) - float(p["x_min"])
        if isinstance(p.get("names"), list):
            params["n_names"] = float(len(p["names"]))
        if p.get("flip") is not None:
            params["flip"] = 1.0 if p["flip"] else -1.0
    return onehot + [params[k] for k in PARAM_KEYS]


def candidate_chain(name: str, params: dict) -> list[tuple[str, dict]]:
    """A configuration move only shows its effect after a solve."""
    chain = [(name, params)]
    if name in A.REGISTRY and not A.REGISTRY[name].solves:
        chain.append(("solve_full", {}))
    return chain


def _canonical(name: str, params: dict | None) -> dict:
    """The parameters as the service stores them (defaults filled in), so a
    candidate ``{"via_cost": 8}`` and the executed event compare equal."""
    adef = A.REGISTRY.get(name)
    if adef is None:
        return dict(params or {})
    try:
        return adef.params(**(params or {})).model_dump(mode="json")
    except Exception:
        return dict(params or {})


def chain_key(chain: list[tuple[str, dict]]) -> str:
    return " + ".join(action_key(n, _canonical(n, p)) for n, p in chain)


def build_samples(service) -> list[dict]:
    """(before-vector, action chain, outcome) for every non-baseline solve."""
    samples = []
    # The test split is the judge: it must never become training data (SPEC invariant 2).
    # A probe repeats a recorded state under a new id, which could land a held-out state in training.
    # Confidential designs stay out too: rankings reach cloud operators, and a mean over
    # one sample would tell them how one customer cell reacted.
    for row in service.db.query("SELECT id FROM episodes WHERE tags NOT LIKE '%replay%' AND split != 'test'"
                                " AND tags NOT LIKE '%\"probe\"%' AND confidential = 0"
                                " ORDER BY created_at, id"):
        ep = service.episode(row["id"], full=True)
        cfg = ep["initial_config"]
        netlist = service._netlist_stats(cfg)
        prev_vec = None
        chain: list[tuple[str, dict]] = []
        for ev in ep["events"]:
            if ev["kind"] != "action":
                continue
            adef = A.REGISTRY.get(ev["action"])
            if adef is None:
                continue
            res = ev.get("result")
            if not adef.solves:
                if ev["action"] not in ("finish",):
                    chain.append((ev["action"], ev["params"]))
                if ev.get("config_after"):
                    cfg = ev["config_after"]
                continue
            chain.append((ev["action"], ev["params"]))
            if res and prev_vec is not None and not (res.get("delta") or {}).get("baseline"):
                d = res.get("delta") or {}
                samples.append({
                    "episode": ep["id"], "seq": ev["seq"], "x_state": prev_vec,
                    "x_action": encode_action(chain), "key": chain_key(chain),
                    "feasible": 1.0 if d.get("feasible", not d.get("feasibility_lost")) else 0.0,
                    "rel": d.get("objective_rel"), "split": ep["split"], "created_at": ep["created_at"]})
            if res and res["status"] in ("OPTIMAL", "FEASIBLE"):
                cfg = ev["config_after"] or cfg
                prev_vec = F.featurize(cfg, {**res, "layout_metrics": res.get("metrics")}, netlist)[0]
            chain = []
    return samples


def count_samples(db: Database) -> int:
    """How many train-split samples build_samples would return, in one SQL query.

    A solving step with a result that is not a baseline, in a non-replay train
    episode, after an earlier solved step of the same episode. Cheap enough to
    ask on every flywheel tick; build_samples folds every episode.
    """
    marks = ",".join("?" * len(SOLVING))
    row = db.one(
        "SELECT COUNT(*) AS n FROM results r JOIN events v ON v.id = r.event_id"
        " JOIN episodes e ON e.id = v.episode_id"
        f" WHERE v.kind = 'action' AND v.action IN ({marks})"
        " AND e.split = 'train' AND e.tags NOT LIKE '%replay%' AND e.confidential = 0"
        " AND e.tags NOT LIKE '%\"probe\"%'"
        " AND COALESCE(json_extract(r.delta, '$.baseline'), 0) = 0"
        " AND EXISTS (SELECT 1 FROM events v2 JOIN results r2 ON r2.event_id = v2.id"
        "             WHERE v2.episode_id = v.episode_id AND v2.seq < v.seq AND v2.kind = 'action'"
        "             AND r2.status IN ('OPTIMAL', 'FEASIBLE'))", SOLVING)
    return int(row["n"]) if row else 0


def holdout_split(frac: float) -> str:
    """Identifies the held-out rule, recorded on each version's eval."""
    return f"sha256/{frac:g}"


def is_holdout(episode_id: str, frac: float) -> bool:
    """About ``frac`` of episodes, by a hash of the id: once held out, always held out."""
    if frac <= 0:
        return False
    h = int(hashlib.sha256(episode_id.encode("utf-8")).hexdigest()[:8], 16)
    return h % 10_000 < frac * 10_000


class EffectPredictor:
    def __init__(self, db: Database, models_dir: Path, min_samples: int = 30, *,
                 retrain_every: int = 20, gate_tol: float = 0.01, holdout_frac: float = 0.2, service=None):
        self.db = db
        self.models_dir = Path(models_dir)
        self.min_samples = min_samples
        self.retrain_every = retrain_every
        self.gate_tol = gate_tol
        self.holdout_frac = holdout_frac
        self.service = service
        # Training, the gate and promotion run one at a time (the flywheel calls
        # from a background thread, the UI from a request). Inference never
        # waits: it reads one (version, bundle) snapshot that is swapped whole.
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._active: tuple[int, dict] | None = None
        self._loaded_for: int | None = None     # the active row last loaded (or tried)
        self._fallback: dict = {}               # empirical means while no version is active
        self._fallback_pool: int | None = None  # sample count they were computed from
        self._ensure_schema()
        self._load_active()

    def configure(self, *, service=None, retrain_every: int | None = None, gate_tol: float | None = None,
                  holdout_frac: float | None = None) -> EffectPredictor:
        """Platform wiring ([implicit] in platform.py): settings, and the service maybe_retrain reads."""
        if service is not None:
            self.service = service
        if retrain_every is not None:
            self.retrain_every = int(retrain_every)
        if gate_tol is not None:
            self.gate_tol = float(gate_tol)
        if holdout_frac is not None:
            self.holdout_frac = float(holdout_frac)
        return self

    @property
    def active_version(self) -> int | None:
        a = self._active
        return a[0] if a else None

    # ------------------------------------------------------------- schema
    def _ensure_schema(self) -> None:
        promotions.ensure(self.db)
        for stmt in LOG_SCHEMA.split(";"):
            if stmt.strip():
                self.db.execute(stmt)
        have = {r["name"] for r in self.db.query("PRAGMA table_info(predictor_versions)")}
        missing = [c for c in _COLUMNS if c not in have]
        if not missing:
            return
        migrated = None
        try:
            with self.db.transaction() as db:
                for col in missing:
                    db.execute(f"ALTER TABLE predictor_versions ADD COLUMN {col} {_COLUMNS[col]}")
                if "pool_samples" in missing:
                    # Versions before the gate trained on every sample there was.
                    db.execute("UPDATE predictor_versions SET pool_samples = samples")
                if "status" in missing:
                    # Before the gate the newest version was the one in use: it stays active.
                    rows = db.query("SELECT version FROM predictor_versions ORDER BY version DESC")
                    if rows:
                        newest = rows[0]["version"]
                        db.execute("UPDATE predictor_versions SET status='active', promoted_at=created_at"
                                   " WHERE version=?", (newest,))
                        db.execute("UPDATE predictor_versions SET status='retired' WHERE version<?", (newest,))
                        migrated = (newest, [r["version"] for r in rows[1:]])
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise
            return                       # another process migrated first
        if migrated:
            promotions.record(self.db, "predictor", str(migrated[0]), "promoted",
                              "migration: the newest version stays active; older ones retired",
                              {"retired": migrated[1]})

    # ------------------------------------------------------------- loading
    def _active_row(self) -> dict | None:
        return self.db.one("SELECT * FROM predictor_versions WHERE status='active'"
                           " ORDER BY promoted_at DESC, version DESC LIMIT 1")

    def _load_bundle(self, row: dict) -> dict | None:
        path = Path(row["path"])
        if not path.is_file() and (self.models_dir / path.name).is_file():
            path = self.models_dir / path.name          # the data directory was moved
        try:
            bundle = joblib.load(path)
        except Exception:
            logger.warning(f"could not load predictor {row['path']}")
            return None
        if bundle.get("feature_version") != F.VERSION or bundle.get("action_names") != ACTION_NAMES:
            logger.warning(f"predictor v{row['version']} was trained on another feature/action layout; ignoring it")
            return None
        return bundle

    def _load_active(self) -> None:
        row = self._active_row()
        self._loaded_for = row["version"] if row else None
        bundle = self._load_bundle(row) if row else None
        self._active = (row["version"], bundle) if bundle is not None else None

    def _sync(self) -> tuple[int, dict] | None:
        """Follow a promotion made by another process (a night-queue script) without a restart."""
        row = self.db.one("SELECT version FROM predictor_versions WHERE status='active'"
                          " ORDER BY promoted_at DESC, version DESC LIMIT 1")
        if (row["version"] if row else None) != self._loaded_for:
            self._load_active()
        return self._active

    # ------------------------------------------------------------- training
    def _holdout(self, episode_id: str) -> bool:
        return is_holdout(episode_id, self.holdout_frac)

    def train(self, service=None, *, samples: list[dict] | None = None) -> dict:
        """Train a candidate on the training episodes and gate it against the active version.

        ``samples`` (default: build_samples) lets tests and offline studies
        train on a chosen sample set; the held-out rule still applies.
        """
        with self._lock:
            service = service or self.service
            if samples is None:
                if service is None:
                    raise ValueError("train needs the ActionService (or explicit samples)")
                samples = build_samples(service)
            pool = [s for s in samples if s.get("split", "train") == "train"]
            if len(pool) < self.min_samples:
                if self._active is None:
                    self._fallback = _empirical(pool)
                return {"trained": False, "samples": len(pool), "min_samples": self.min_samples,
                        "note": "below threshold; using per-action empirical means",
                        "status": "skipped", "reason": f"{len(pool)} samples, {self.min_samples} needed",
                        "active_version": self.active_version}
            fit = [s for s in pool if not self._holdout(s["episode"])]
            held = [s for s in pool if self._holdout(s["episode"])]
            if not fit:
                return {"trained": False, "samples": len(pool), "min_samples": self.min_samples,
                        "note": "every training episode fell in the held-out split",
                        "status": "skipped", "reason": "no training episodes outside the held-out split",
                        "active_version": self.active_version}
            # The empirical means are part of the model's answers: fit fold only.
            bundle = _fit(fit, _empirical(fit))
            own = _evaluate(bundle, held)
            metrics = {"samples": len(pool), "fit_samples": len(fit), "holdout_samples": len(held),
                       "feasible_samples": sum(1 for s in fit if s["feasible"] and s["rel"] is not None),
                       "feasible_acc": own["feasible_acc"], "rel_mae": own["rel_mae"],
                       "pairwise_rank_acc": own["pairwise_rank_acc"], "brier": own["brier"]}
            version = self._insert_candidate(bundle, metrics, len(pool))
            decision, reason, ev = self._gate(version, bundle, held, own, fit)
            self._decide(version, decision, reason, ev)
            status = "active" if decision == "promoted" else "rejected"
            return {"trained": True, "version": version, **metrics, "status": status, "reason": reason,
                    "metrics": ev, "active_version": self.active_version}

    def _insert_candidate(self, bundle: dict, metrics: dict, pool: int) -> int:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        counted = count_samples(self.db)
        with self.db.transaction() as db:
            version = (db.one("SELECT MAX(version) AS v FROM predictor_versions")["v"] or 0) + 1
            path = self.models_dir / f"predictor-v{version}.joblib"
            db.execute("INSERT INTO predictor_versions (version, created_at, samples, metrics, path, status,"
                       " pool_samples) VALUES (?,?,?,?,?,?,?)",
                       (version, now(), pool, dumps(metrics), str(path), "candidate", counted))
        joblib.dump(bundle, path)
        return version

    def _gate(self, version: int, bundle: dict, held: list[dict], own: dict,
              fit: list[dict]) -> tuple[str, str, dict]:
        tol = self.gate_tol
        split = holdout_split(self.holdout_frac)
        ev = {"split": split, "tol": tol, "candidate_version": version, "active_version": None,
              "holdout": {"samples": len(held), "episodes": len({s["episode"] for s in held})},
              "candidate": own, "active": None}
        row = self._active_row()
        if row is None:
            return "promoted", "first version: nothing active to compare with", ev
        ev["active_version"] = row["version"]
        current = self._load_bundle(row)
        if current is None:
            return "promoted", f"active v{row['version']} cannot be loaded (missing file or old layout)", ev
        cand = own
        if (loads(row.get("eval"), {}) or {}).get("split") == split:
            act = _evaluate(current, held)
            ev["compared_on"] = "held-out split"
        else:
            # The active version predates this split (or used another fraction), so
            # it may have trained on today's held-out episodes, which would flatter it.
            known = [s for s in fit if (s.get("created_at") or 0) <= row["created_at"]]
            newer = [s for s in held if (s.get("created_at") or 0) > row["created_at"]]
            if len(known) >= self.min_samples:
                act = _evaluate(_fit(known, _empirical(known)), held)
                ev["compared_on"] = (f"held-out split; v{row['version']} trained on part of it, so its own training"
                                     " data was refit without it")
                ev["active_as_is"] = _evaluate(current, held)
            elif len(newer) >= MIN_COMPARE:
                cand, act = _evaluate(bundle, newer), _evaluate(current, newer)
                ev["compared_on"] = f"held-out episodes newer than v{row['version']}"
                ev["candidate"] = cand
            else:
                act = _evaluate(current, held)
                ev["compared_on"] = f"held-out split, part of which v{row['version']} may have trained on"
        ev["active"] = act
        checks, ok = [], True
        ca, aa = cand.get("pairwise_rank_acc"), act.get("pairwise_rank_acc")
        if ca is not None and aa is not None:
            ok &= ca >= aa - tol
            checks.append(f"rank accuracy {ca:.3f} vs {aa:.3f}")
        cb, ab = cand.get("brier"), act.get("brier")
        if cb is not None and ab is not None:
            ok &= cb <= ab + tol
            checks.append(f"feasibility Brier {cb:.4f} vs {ab:.4f}")
        if not checks:
            return "rejected", f"nothing to compare on ({len(held)} held-out samples); v{row['version']} stays", ev
        if ok and ca is not None and ca < CHANCE:
            ev["chance"] = CHANCE
            return "rejected", (f"no worse than v{row['version']}, but it ranks worse than a coin toss"
                                f" ({ca:.3f} < {CHANCE:g}): " + "; ".join(checks)), ev
        verdict = "no worse than" if ok else "worse than"
        return ("promoted" if ok else "rejected"), f"{verdict} v{row['version']} (tol {tol:g}): " + "; ".join(checks), ev

    def _decide(self, version: int, decision: str, reason: str, ev: dict, *, store_eval: bool = True) -> None:
        """Apply a decision; ``store_eval`` keeps a manual promotion from overwriting the gate's eval."""
        retired = []
        with self.db.transaction() as db:
            if store_eval:
                db.execute("UPDATE predictor_versions SET eval=? WHERE version=?", (dumps(ev), version))
            if decision == "promoted":
                retired = [r["version"] for r in db.query(
                    "SELECT version FROM predictor_versions WHERE status='active' AND version != ?", (version,))]
                db.execute("UPDATE predictor_versions SET status='retired' WHERE status='active' AND version != ?",
                           (version,))
                db.execute("UPDATE predictor_versions SET status='active', promoted_at=? WHERE version=?",
                           (now(), version))
            else:
                db.execute("UPDATE predictor_versions SET status='rejected' WHERE version=?", (version,))
        promotions.record(self.db, "predictor", str(version), decision, reason, ev)
        for v in retired:
            promotions.record(self.db, "predictor", str(v), "retired", f"replaced by v{version}",
                              {"replaced_by": version})
        if decision == "promoted":
            self._load_active()

    def promote(self, version: int, reason: str = "manual") -> dict:
        """Make ``version`` the active one regardless of the gate (a person's override)."""
        with self._lock:
            row = self.db.one("SELECT * FROM predictor_versions WHERE version=?", (int(version),))
            if row is None:
                raise KeyError(f"no predictor version {version}")
            if self._load_bundle(row) is None:
                raise ValueError(f"predictor v{version} cannot be loaded (missing file or another feature layout)")
            previous = self.active_version
            if row["status"] == "active" and previous == row["version"]:
                return {"version": row["version"], "status": "active", "reason": "already active",
                        "previous_active": previous, "metrics": loads(row["eval"], {}) or {}}
            metrics = {"previous_active": previous, "previous_status": row["status"],
                       "eval": loads(row["eval"], {}) or {}, "metrics": loads(row["metrics"], {}) or {}}
            self._decide(row["version"], "promoted", reason, metrics, store_eval=False)
            return {"version": row["version"], "status": "active", "reason": reason,
                    "previous_active": previous, "metrics": metrics}

    def retrain_status(self, min_new: int | None = None) -> dict:
        """New train samples since the last training run (of any outcome), and whether one is due.

        Counted from the newest version, not the active one: a rejected
        candidate has already seen those samples, and counting from the active
        version would retrain on the same data on every tick.
        """
        min_new = self.retrain_every if min_new is None else max(0, int(min_new))
        pool = count_samples(self.db)
        last = self.db.one("SELECT version, COALESCE(pool_samples, samples) AS pool FROM predictor_versions"
                           " ORDER BY version DESC LIMIT 1")
        if last is None:
            return {"pool": pool, "last_version": None, "last_pool": 0, "new": pool, "min_new": min_new,
                    "min_samples": self.min_samples, "due": pool >= self.min_samples, "cold_start": True}
        new = max(0, pool - int(last["pool"] or 0))
        return {"pool": pool, "last_version": last["version"], "last_pool": last["pool"], "new": new,
                "min_new": min_new, "min_samples": self.min_samples,
                "due": new >= min_new and pool >= self.min_samples, "cold_start": False}

    def maybe_retrain(self, min_new: int | None = None, service=None) -> dict | None:
        """Train a candidate and run the gate if enough new samples arrived; else None.

        Returns ``{version, status, reason, metrics}``. The default threshold
        is ``retrain_every`` (setting PREDICTOR_RETRAIN_EVERY); with no version
        yet it trains as soon as there are ``min_samples`` samples, and until
        then refreshes the per-action empirical means the agent ranks by.
        """
        with self._lock:
            st = self.retrain_status(min_new)
            if not st["due"]:
                if (st["cold_start"] and self._active is None and st["pool"] != self._fallback_pool
                        and (service or self.service) is not None):
                    # Below the threshold the agent ranks by per-action empirical means:
                    # keep them current (train() stores them and makes no version).
                    self.train(service)
                    self._fallback_pool = st["pool"]
                return None
            out = self.train(service)
        if not out.get("trained"):
            return None
        return {k: out[k] for k in ("version", "status", "reason", "metrics")}

    # ------------------------------------------------------------ inference
    def rank(self, state: dict, _opts: dict | None = None,
             candidates: list[tuple[str, dict]] | None = None) -> list[dict]:
        candidates = candidates or A.CANDIDATES
        if not state.get("last_result"):
            return [{"action": "solve_full", "params": {}, "score": None,
                     "note": "no solution yet: solve first", "source": "rule", "version": None}]
        # One snapshot for the whole ranking: a promotion mid-call cannot mix versions.
        active = self._sync()
        version, model = active if active else (None, None)
        fallback = (model.get("fallback") or {}) if model is not None else self._fallback
        chains = [candidate_chain(name, params) for name, params in candidates]
        p_all = rel_all = None
        if model is not None and chains:
            X = np.array([state["vector"] + encode_action(c) for c in chains], dtype=float)
            if model["clf"] is not None:
                p_all = model["clf"].predict_proba(X)[:, -1]
            if model["reg"] is not None:
                rel_all = model["reg"].predict(X)
        out = []
        for i, ((name, params), chain) in enumerate(zip(candidates, chains)):
            p_feas = None if p_all is None else float(p_all[i])
            rel = None if rel_all is None else float(rel_all[i])
            source = f"model-v{version}" if model is not None else "none"
            key = chain_key(chain)
            if rel is None and key in fallback:
                fb = fallback[key]
                rel = fb["rel"]
                p_feas = fb["feasible"] if p_feas is None else p_feas
                source = f"empirical(n={fb['n']})"
            score = None if rel is None else (p_feas if p_feas is not None else 1.0) * (-rel)
            out.append({"action": name, "params": params, "chain": " + ".join(action_key(n, p) for n, p in chain),
                        "p_feasible": _r(p_feas), "expected_rel_delta": _r(rel), "score": _r(score),
                        "source": source, "version": version})
        out.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
        return out

    def info(self) -> dict:
        rows = self.db.query("SELECT version, created_at, samples, metrics, status, eval, promoted_at, pool_samples"
                             " FROM predictor_versions ORDER BY version DESC")
        active = self._sync()
        for r in rows:
            r["metrics"] = loads(r["metrics"], {})
            r["eval"] = loads(r["eval"], {}) or {}
            r["active"] = active is not None and r["version"] == active[0]
        fallback = (active[1].get("fallback") or {}) if active else self._fallback
        return {"active_version": active[0] if active else None, "min_samples": self.min_samples,
                "versions": rows, "empirical_keys": len(fallback),
                "active": next((r for r in rows if r["active"]), None),
                "gate": {"tol": self.gate_tol, "holdout_frac": self.holdout_frac,
                         "split": holdout_split(self.holdout_frac), "retrain_every": self.retrain_every},
                "retrain": self.retrain_status()}

    # ------------------------------------------------- what the agent was shown
    def log_shown(self, episode_id: str, turn: int, ranking: list[dict]) -> int:
        """Record the ranking shown to an agent (LocalAgent.brief). Never raises."""
        try:
            last = self.db.one("SELECT COALESCE(MAX(seq), 0) AS s FROM events WHERE episode_id=?", (episode_id,))
            seq, ts, n = int(last["s"]) if last else 0, now(), 0
            with self.db.transaction() as db:
                for pos, r in enumerate(r for r in ranking if r.get("action")):
                    chain = candidate_chain(r["action"], r.get("params") or {})
                    cur = db.execute(
                        "INSERT OR IGNORE INTO prediction_log (ts, episode_id, turn, seq, pos, version, source,"
                        " chain, action_key, predicted, p_feasible, score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (ts, episode_id, int(turn or 0), seq, pos, _version_of(r), r.get("source") or "",
                         r.get("chain") or "", chain_key(chain), r.get("expected_rel_delta"),
                         r.get("p_feasible"), r.get("score")))
                    n += max(cur.rowcount, 0)
            return n
        except Exception:
            logger.exception(f"could not log the ranking shown in {episode_id}")
            return 0

    def resolve_log(self) -> int:
        """Fill in what followed each logged ranking: the next move and its result."""
        with self._log_lock:
            done = 0
            for p in self.db.query("SELECT DISTINCT episode_id, seq FROM prediction_log WHERE resolved=0"):
                nxt = self._next_move(p["episode_id"], p["seq"])
                if nxt is None:
                    continue
                outcome, key, delta, realized_seq = nxt
                rel = feasible = None
                if outcome == "moved":
                    rel = delta.get("objective_rel")
                    feasible = 1 if delta.get("feasible", not delta.get("feasibility_lost")) else 0
                self.db.execute(
                    "UPDATE prediction_log SET resolved=1, outcome=?, taken_key=?, realized_seq=?,"
                    " taken = CASE WHEN action_key = ? THEN 1 ELSE 0 END,"
                    " realized = CASE WHEN action_key = ? THEN ? END,"
                    " realized_feasible = CASE WHEN action_key = ? THEN ? END"
                    " WHERE episode_id=? AND seq=? AND resolved=0",
                    (outcome, key, realized_seq, key, key, rel, key, feasible, p["episode_id"], p["seq"]))
                done += 1
            return done

    def _next_move(self, episode_id: str, seq: int):
        """``(outcome, chain key, delta, seq)`` of the first move after ``seq``; None while undecided."""
        evs = self.db.query("SELECT v.seq, v.kind, v.action, v.params, r.status, r.delta FROM events v"
                            " LEFT JOIN results r ON r.event_id = v.id WHERE v.episode_id=? AND v.seq>?"
                            " ORDER BY v.seq", (episode_id, seq))
        chain: list[tuple[str, dict]] = []
        for ev in evs:
            if ev["kind"] == "verdict":
                return "closed", None, {}, ev["seq"]
            if ev["kind"] != "action":
                continue
            if ev["action"] == "finish":
                return "finished", None, {}, ev["seq"]
            adef = A.REGISTRY.get(ev["action"])
            if adef is None:
                continue
            chain.append((ev["action"], loads(ev["params"], {}) or {}))
            if adef.solves:
                if ev["status"] is None:
                    return None                         # still solving
                return "moved", chain_key(chain), loads(ev["delta"], {}) or {}, ev["seq"]
        ep = self.db.one("SELECT status FROM episodes WHERE id=?", (episode_id,))
        if ep is None or ep["status"] != "open":
            return "closed", None, {}, None
        return None

    def calibration(self, recent: int = 20) -> dict:
        """Predicted vs realized for the moves agents made after seeing a ranking.

        Per version: ``n`` taken suggestions with a realized change, ``mae`` and
        ``sign_accuracy`` of the predicted relative change (|x| < 0.1% counts as
        zero), ``brier`` of P(feasible), and ``followed_rate``: how often the
        agent's next move was the top-ranked suggestion (turns where it moved;
        finishing or closing is not a move).
        """
        self.resolve_log()
        rows = self.db.query("SELECT * FROM prediction_log ORDER BY id")
        turns: dict[tuple, list[dict]] = defaultdict(list)
        for r in rows:
            turns[(r["episode_id"], r["seq"])].append(r)
        groups: dict[str, list[list[dict]]] = defaultdict(list)
        for t in turns.values():
            t.sort(key=lambda r: r["pos"])
            groups[_vkey(t[0]["version"])].append(t)
        per_version = {k: _calib(ts) for k, ts in sorted(groups.items(), key=lambda kv: _vorder(kv[0]))}
        latest = sorted(turns.values(), key=lambda t: -max(r["id"] for r in t))[:max(0, int(recent))]
        return {"per_version": per_version, "all": _calib(list(turns.values())),
                "recent": [_turn_view(t) for t in latest], "active_version": self.active_version,
                "sign_eps": SIGN_EPS}


# ---------------------------------------------------------------- helpers
def _matrix(samples: list[dict]) -> np.ndarray:
    return np.array([s["x_state"] + s["x_action"] for s in samples], dtype=float)


def _fit(samples: list[dict], fallback: dict) -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    X = _matrix(samples)
    yf = np.array([s["feasible"] for s in samples], dtype=float)
    clf = None
    if len(set(yf.tolist())) > 1:
        clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, random_state=0).fit(X, yf)
    feas = [i for i, s in enumerate(samples) if s["feasible"] and s["rel"] is not None]
    reg = None
    if len(feas) >= 10:
        yr = np.array([samples[i]["rel"] for i in feas], dtype=float)
        reg = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.08, random_state=0).fit(X[feas], yr)
    return {"clf": clf, "reg": reg, "fallback": fallback, "feature_version": F.VERSION,
            "action_names": ACTION_NAMES, "base_feasible": float(yf.mean()) if len(yf) else 1.0}


def _predict(bundle: dict, samples: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """What rank() would answer for each sample: P(feasible) and the expected relative change.

    No regressor and no empirical mean for the key: 0.0 (no change expected).
    No classifier and no empirical rate: the training base rate.
    """
    n = len(samples)
    X = _matrix(samples)
    p = np.full(n, np.nan)
    rel = np.full(n, np.nan)
    if bundle.get("clf") is not None:
        p = bundle["clf"].predict_proba(X)[:, -1].astype(float)
    if bundle.get("reg") is not None:
        rel = bundle["reg"].predict(X).astype(float)
    fb = bundle.get("fallback") or {}
    for i, s in enumerate(samples):
        e = fb.get(s["key"])
        if e is not None and np.isnan(rel[i]) and e.get("rel") is not None:
            rel[i] = e["rel"]
            if np.isnan(p[i]):
                p[i] = e["feasible"]
    base = float(bundle.get("base_feasible", 1.0))
    return np.where(np.isnan(p), base, p), np.where(np.isnan(rel), 0.0, rel)


def _evaluate(bundle: dict, samples: list[dict]) -> dict:
    out = {"n": len(samples), "n_rel": 0, "pairwise_rank_acc": None, "rel_mae": None, "brier": None,
           "feasible_acc": None}
    if not samples:
        return out
    p, rel = _predict(bundle, samples)
    yf = np.array([s["feasible"] for s in samples], dtype=float)
    out["brier"] = round(float(np.mean((p - yf) ** 2)), 4)
    out["feasible_acc"] = round(float(np.mean((p >= 0.5) == (yf >= 0.5))), 3)
    idx = [i for i, s in enumerate(samples) if s["feasible"] and s["rel"] is not None]
    out["n_rel"] = len(idx)
    if idx:
        truth = np.array([samples[i]["rel"] for i in idx], dtype=float)
        out["rel_mae"] = round(float(np.mean(np.abs(rel[idx] - truth))), 4)
        out["pairwise_rank_acc"] = _pairwise(rel[idx], truth)
    return out


def _empirical(samples: list[dict]) -> dict:
    acc: dict[str, list] = defaultdict(list)
    for s in samples:
        acc[s["key"]].append(s)
    out = {}
    for key, ss in acc.items():
        rels = [s["rel"] for s in ss if s["rel"] is not None]
        out[key] = {"n": len(ss), "feasible": round(sum(s["feasible"] for s in ss) / len(ss), 3),
                    "rel": round(float(np.mean(rels)), 4) if rels else None}
    return out


def _pairwise(pred, truth) -> float | None:
    """Share of pairs with different true effects that the prediction orders the same way."""
    pred = np.asarray(pred, dtype=float)
    truth = np.asarray(truth, dtype=float)
    good = total = 0
    for i in range(len(pred) - 1):
        dt = truth[i + 1:] - truth[i]
        dp = pred[i + 1:] - pred[i]
        mask = dt != 0
        total += int(mask.sum())
        good += int(((dp * dt) > 0)[mask].sum())
    return round(good / total, 3) if total else None


def _version_of(item: dict) -> int | None:
    if item.get("version") is not None:
        return int(item["version"])
    src = str(item.get("source") or "")
    return int(src[len("model-v"):]) if src.startswith("model-v") and src[len("model-v"):].isdigit() else None


def _vkey(version) -> str:
    return "empirical" if version is None else str(version)


def _vorder(key: str):
    return (0, int(key)) if key.isdigit() else (1, 0)


def _sign(x: float) -> int:
    return 0 if abs(x) < SIGN_EPS else (1 if x > 0 else -1)


def _calib(turns: list[list[dict]]) -> dict:
    moved = [t for t in turns if t[0]["outcome"] == "moved"]
    taken = [r for t in moved for r in t if r["taken"] == 1]
    pairs = [(r["predicted"], r["realized"]) for r in taken
             if r["predicted"] is not None and r["realized"] is not None]
    fe = [(r["p_feasible"], r["realized_feasible"]) for r in taken
          if r["p_feasible"] is not None and r["realized_feasible"] is not None]
    return {
        "turns": len(turns), "pending": sum(1 for t in turns if not t[0]["resolved"]), "moved": len(moved),
        "n": len(pairs),
        "mae": round(float(np.mean([abs(p - r) for p, r in pairs])), 4) if pairs else None,
        "sign_accuracy": round(sum(_sign(p) == _sign(r) for p, r in pairs) / len(pairs), 3) if pairs else None,
        "brier": round(float(np.mean([(p - y) ** 2 for p, y in fe])), 4) if fe else None,
        "followed_rate": round(sum(1 for t in moved if t[0]["taken"] == 1) / len(moved), 3) if moved else None,
        "in_shown_rate": round(sum(1 for t in moved if any(r["taken"] == 1 for r in t)) / len(moved), 3)
        if moved else None,
    }


def _turn_view(t: list[dict]) -> dict:
    top = t[0]
    hit = next((r for r in t if r["taken"] == 1), None)
    return {"episode_id": top["episode_id"], "turn": top["turn"], "seq": top["seq"], "ts": top["ts"],
            "version": top["version"], "source": top["source"],
            "outcome": top["outcome"] if top["resolved"] else "pending",
            "shown": [{"chain": r["chain"], "predicted": r["predicted"], "p_feasible": r["p_feasible"]} for r in t],
            "top": top["chain"], "followed": (top["taken"] == 1) if top["outcome"] == "moved" else None,
            "taken": top["taken_key"], "realized_seq": top["realized_seq"],
            "predicted": hit["predicted"] if hit else None, "realized": hit["realized"] if hit else None,
            "realized_feasible": hit["realized_feasible"] if hit else None}


def _r(v):
    return None if v is None else round(v, 4)
