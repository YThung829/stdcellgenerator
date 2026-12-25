"""Implicit brain #1: the action-effect predictor (a learned Q-function).

    (state features, action, parameters)  ->  P(still feasible), expected relative Δobjective

Every solving step in the episode database is a training sample, including
the failures (which is where P(feasible) learns anything). The model is
scikit-learn gradient boosting -- small, fast, CPU-only -- and is versioned:
each training run writes ``models/predictor-v<N>.joblib`` and a row in
``predictor_versions``; the agent always reads the latest.

Below ``min_samples`` the predictor falls back to per-action empirical means,
so it is useful from the first few episodes and never pretends to know more
than the data says (``source`` tells which one answered).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
from loguru import logger

from cellgen_platform import actions as A
from cellgen_platform import features as F
from cellgen_platform.db import Database, dumps, loads, now
from cellgen_platform.knowledge import action_key

ACTION_NAMES = sorted(A.REGISTRY)
PARAM_KEYS = ["metal_cost", "via_cost", "virtual_edge_cost", "count", "value", "window", "n_names", "flip"]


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


def build_samples(service) -> list[dict]:
    """(before-vector, action chain, outcome) for every non-baseline solve."""
    samples = []
    # The test split is the judge: it must never become training data (SPEC invariant 2).
    for row in service.db.query("SELECT id FROM episodes WHERE tags NOT LIKE '%replay%' AND split != 'test'"):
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
                    "x_action": encode_action(chain), "key": " + ".join(action_key(n, p) for n, p in chain),
                    "feasible": 1.0 if d.get("feasible", not d.get("feasibility_lost")) else 0.0,
                    "rel": d.get("objective_rel"), "split": ep["split"]})
            if res and res["status"] in ("OPTIMAL", "FEASIBLE"):
                cfg = ev["config_after"] or cfg
                prev_vec = F.featurize(cfg, {**res, "layout_metrics": res.get("metrics")}, netlist)[0]
            chain = []
    return samples


class EffectPredictor:
    def __init__(self, db: Database, models_dir: Path, min_samples: int = 30):
        self.db = db
        self.models_dir = Path(models_dir)
        self.min_samples = min_samples
        self._model = None
        self._version = None
        self._fallback: dict = {}
        self._load_latest()

    # ------------------------------------------------------------- training
    def train(self, service) -> dict:
        samples = [s for s in build_samples(service) if s["split"] == "train"]
        self._fallback = _empirical(samples)
        if len(samples) < self.min_samples:
            return {"trained": False, "samples": len(samples), "min_samples": self.min_samples,
                    "note": "below threshold; using per-action empirical means"}
        from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
        from sklearn.model_selection import train_test_split

        X = np.array([s["x_state"] + s["x_action"] for s in samples], dtype=float)
        yf = np.array([s["feasible"] for s in samples])
        feas = [i for i, s in enumerate(samples) if s["feasible"] and s["rel"] is not None]
        metrics: dict = {"samples": len(samples), "feasible_samples": len(feas)}

        clf = None
        if len(set(yf)) > 1:
            clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08)
            Xtr, Xte, ytr, yte = train_test_split(X, yf, test_size=0.25, random_state=0, stratify=yf)
            clf.fit(Xtr, ytr)
            metrics["feasible_acc"] = round(float(clf.score(Xte, yte)), 3)
            clf.fit(X, yf)
        reg = None
        if len(feas) >= 10:
            Xr = X[feas]
            yr = np.array([samples[i]["rel"] for i in feas], dtype=float)
            reg = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.08)
            Xtr, Xte, ytr, yte = train_test_split(Xr, yr, test_size=0.25, random_state=0)
            reg.fit(Xtr, ytr)
            pred = reg.predict(Xte)
            metrics["rel_mae"] = round(float(np.mean(np.abs(pred - yte))), 4)
            # Ranking quality: does the predictor order pairs of moves correctly?
            metrics["pairwise_rank_acc"] = _pairwise(pred, yte)
            reg.fit(Xr, yr)

        version = (self.db.one("SELECT MAX(version) AS v FROM predictor_versions")["v"] or 0) + 1
        path = self.models_dir / f"predictor-v{version}.joblib"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        joblib.dump({"clf": clf, "reg": reg, "fallback": self._fallback, "feature_version": F.VERSION,
                     "action_names": ACTION_NAMES}, path)
        self.db.execute("INSERT INTO predictor_versions (version, created_at, samples, metrics, path)"
                        " VALUES (?,?,?,?,?)", (version, now(), len(samples), dumps(metrics), str(path)))
        self._load_latest()
        return {"trained": True, "version": version, **metrics}

    def _load_latest(self) -> None:
        row = self.db.one("SELECT * FROM predictor_versions ORDER BY version DESC LIMIT 1")
        if not row:
            return
        try:
            bundle = joblib.load(row["path"])
        except Exception:
            logger.warning(f"could not load predictor {row['path']}")
            return
        if bundle.get("feature_version") != F.VERSION or bundle.get("action_names") != ACTION_NAMES:
            logger.warning("predictor was trained on another feature/action layout; ignoring it")
            return
        self._model = bundle
        self._version = row["version"]
        self._fallback = bundle.get("fallback", {})

    # ------------------------------------------------------------ inference
    def rank(self, state: dict, _opts: dict | None = None,
             candidates: list[tuple[str, dict]] | None = None) -> list[dict]:
        candidates = candidates or A.CANDIDATES
        if not state.get("last_result"):
            return [{"action": "solve_full", "params": {}, "score": None,
                     "note": "no solution yet: solve first", "source": "rule"}]
        out = []
        for name, params in candidates:
            chain = [(name, params)]
            if not A.REGISTRY[name].solves:
                chain.append(("solve_full", {}))
            key = " + ".join(action_key(n, p) for n, p in chain)
            x = np.array([state["vector"] + encode_action(chain)], dtype=float)
            p_feas, rel, source = None, None, "none"
            if self._model is not None:
                if self._model["clf"] is not None:
                    p_feas = float(self._model["clf"].predict_proba(x)[0][-1])
                if self._model["reg"] is not None:
                    rel = float(self._model["reg"].predict(x)[0])
                source = f"model-v{self._version}"
            if rel is None and key in self._fallback:
                fb = self._fallback[key]
                rel = fb["rel"]
                p_feas = fb["feasible"] if p_feas is None else p_feas
                source = f"empirical(n={fb['n']})"
            score = None if rel is None else (p_feas if p_feas is not None else 1.0) * (-rel)
            out.append({"action": name, "params": params, "chain": key, "p_feasible": _r(p_feas),
                        "expected_rel_delta": _r(rel), "score": _r(score), "source": source})
        out.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
        return out

    def info(self) -> dict:
        rows = self.db.query("SELECT version, created_at, samples, metrics FROM predictor_versions ORDER BY version DESC")
        for r in rows:
            r["metrics"] = loads(r["metrics"], {})
        return {"active_version": self._version, "min_samples": self.min_samples, "versions": rows,
                "empirical_keys": len(self._fallback)}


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
    n = len(pred)
    if n < 2:
        return None
    good = total = 0
    for i in range(n):
        for j in range(i + 1, n):
            if truth[i] == truth[j]:
                continue
            total += 1
            good += (pred[i] - pred[j]) * (truth[i] - truth[j]) > 0
    return round(good / total, 3) if total else None


def _r(v):
    return None if v is None else round(v, 4)
