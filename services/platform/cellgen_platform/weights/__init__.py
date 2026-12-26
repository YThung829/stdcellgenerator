"""The weight tier (docs/flywheel-design.md F7): SFT export -> QLoRA -> serve -> evaluate -> activate.

Integration contract (§7)::

    w = cellgen_platform.weights.registry(platform)
    w.list()                 # versions, newest first, with "active"
    w.active_model()         # "cellgen-ft-v3" or None (Platform.chat_client uses it)
    w.activate("v3"); w.deactivate()
    w.export(include_recovery=True)              # -> manifest {records, path, ...}
    w.train(name="night")                        # -> {job_id, version} (background subprocess)
    w.serve("v3")                                # -> row (ollama model, verified tool call)
    cellgen_platform.weights.evaluate(platform, "v3", n=10)   # -> gate decision, recorded

Training and serving run in the GPU environment (settings.weights_train_python)
as subprocesses; nothing here imports torch.
CLI: ``python -m cellgen_platform.weights export|train|serve|eval|list|activate|deactivate|pipeline``.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from cellgen_platform.weights.jobs import Job, JobRegistry
from cellgen_platform.weights.registry import WeightsRegistry

HERE = Path(__file__).resolve().parent
TRAIN_SCRIPT = HERE / "train_qlora.py"
__all__ = ["WeightsTier", "registry", "evaluate", "export_from_copy", "TRAIN_SCRIPT"]


def _setting(settings, name: str, default):
    return getattr(settings, name, None) or default


class WeightsTier(WeightsRegistry):
    """The registry plus the operations that fill it, for one platform."""

    def __init__(self, platform):
        super().__init__(platform.db)
        self.p = platform
        s = platform.settings
        self.train_python = str(_setting(s, "weights_train_python", r"D:\kns-core\.venv-train\Scripts\python.exe"))
        self.base_model = _setting(s, "weights_base_model", "Qwen/Qwen3-8B")
        self.base_ollama = _setting(s, "weights_base_ollama", "qwen3:8b")
        self.serve_method = _setting(s, "weights_serve", "ollama")
        self.hf_port = int(_setting(s, "weights_hf_port", 8011))
        self.models_root = Path(s.models_dir) / "weights"
        self.exports_root = Path(s.exports_dir) / "sft"
        self.jobs = JobRegistry(self.models_root / "jobs")

    # ------------------------------------------------------------ status
    def train_env(self) -> dict:
        py = Path(self.train_python)
        return {"python": str(py), "available": py.is_file(), "base_model": self.base_model,
                "base_ollama": self.base_ollama, "serve_method": self.serve_method}

    def exports(self) -> list[dict]:
        out = []
        if self.exports_root.is_dir():
            for m in self.exports_root.glob("*/manifest.json"):
                try:
                    man = json.loads(m.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                out.append({k: man.get(k) for k in ("name", "records", "path", "created_at")})
        return sorted(out, key=lambda r: r.get("created_at") or "", reverse=True)

    def manifest(self, name: str | None = None) -> dict | None:
        if name is None:
            ex = self.exports()
            if not ex:
                return None
            name = ex[0]["name"]
        path = self.exports_root / name / "manifest.json"
        if not path.is_file():
            raise KeyError(f"沒有這份匯出：{name}")
        return json.loads(path.read_text(encoding="utf-8"))

    def summary(self) -> dict:
        act = self.active()
        latest = self.exports()[:1]
        return {"versions": self.list(), "active": (act and {"version": act["version"], "model": act["ollama_model"],
                                                              "serve_url": act.get("serve_url")}) or None,
                "active_model": act["ollama_model"] if act else None, "train_env": self.train_env(),
                "latest_export": latest[0] if latest else None, "jobs": self.jobs.list()}

    # ------------------------------------------------------------ export
    def export(self, include_recovery: bool = True, name: str | None = None, include_synth: bool = True) -> dict:
        from cellgen_platform import datasets as D
        return D.export_sft(self.p.service, self.exports_root, name=name, include_recovery=include_recovery,
                            include_synth=include_synth)

    # ------------------------------------------------------------- train
    def train_command(self, data_dir: Path, out_dir: Path, *, base: str, epochs: float = 2, max_steps: int = 0,
                      limit: int = 0, lr: float = 2e-4, max_seq_len: int = 6144, grad_accum: int = 16) -> list[str]:
        return [self.train_python, "-u", str(TRAIN_SCRIPT), "--data", str(data_dir), "--out", str(out_dir),
                "--base", base, "--epochs", str(epochs), "--max-steps", str(int(max_steps or 0)),
                "--limit", str(int(limit or 0)), "--lr", str(lr), "--max-seq-len", str(int(max_seq_len)),
                "--grad-accum", str(int(grad_accum))]

    def train(self, name: str, dataset: str | None = None, base: str | None = None, *, epochs: float = 2,
              max_steps: int = 0, limit: int = 0, lr: float = 2e-4, max_seq_len: int = 6144,
              grad_accum: int = 16, popen=None) -> dict:
        """Start train_qlora.py in the background; the version row follows the job."""
        if not Path(self.train_python).is_file() and popen is None:
            raise ValueError(f"找不到訓練環境：{self.train_python}")
        man = self.manifest(dataset) if dataset or self.exports() else None
        if man is None:
            man = self.export()
        if not man.get("records"):
            raise ValueError("匯出的訓練資料是 0 筆，沒有東西可以訓練")
        base = base or self.base_model
        row = self.create(name=name, base=base, status="training",
                          data_manifest={k: man.get(k) for k in ("name", "path", "records", "data_sha256",
                                                                 "episode_ids_sha256", "created_at", "counts")})
        v = row["version"]
        out = self.models_root / v
        out.mkdir(parents=True, exist_ok=True)
        cmd = self.train_command(Path(man["path"]).parent, out, base=base, epochs=epochs, max_steps=max_steps,
                                 limit=limit, lr=lr, max_seq_len=max_seq_len, grad_accum=grad_accum)
        env = {**os.environ, "PYTHONUTF8": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"}

        def done(job: Job):
            cfg_path = out / "config.json"
            if job.returncode == 0 and (out / "adapter").is_dir() and cfg_path.is_file():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.update(v, status="trained", adapter_path=str(out / "adapter"), train=_train_summary(cfg))
            else:
                self.update(v, status="failed", note=(job.error or "") + "\n" + "\n".join(job.tail(8)))

        self.free_vram()
        kw = {"popen": popen} if popen is not None else {}
        job = self.jobs.run_process("train", cmd, version=v, log_path=out / "train.log", env=env,
                                    on_exit=done, **kw)
        return {"job_id": job.id, "version": v, "command": cmd}

    def free_vram(self) -> list[str]:
        """Unload this platform's own models from Ollama: training needs ~11 of the 16 GB, and with
        less Windows pages it to system memory instead of failing. Ollama reloads on the next call."""
        import httpx
        root = self.p.settings.llm_base_url.rstrip("/").removesuffix("/v1")
        mine = {self.p.settings.llm_model, self.base_ollama}
        out = []
        try:
            for m in httpx.get(f"{root}/api/ps", timeout=5).json().get("models") or []:
                name = m.get("name") or m.get("model") or ""
                if name in mine or name.startswith("cellgen-ft-"):
                    httpx.post(f"{root}/api/generate", json={"model": name, "keep_alive": 0}, timeout=30)
                    out.append(name)
        except Exception:
            pass                                       # no Ollama running: nothing holds the GPU
        if out:
            time.sleep(5)
        return out

    # ------------------------------------------------------------- serve
    def serve(self, version: str, method: str | None = None, verify: bool = True, run=None, client=None) -> dict:
        """Make the version callable (Ollama model, or the HF fallback server), then check one tool call."""
        from cellgen_platform.weights import serve as S
        row = self.get(version)
        method = method or self.serve_method
        vdir = Path(row["adapter_path"]).parent if row["adapter_path"] else self.models_root / version
        kw = {"run": run} if run is not None else {}
        if method == "ollama":
            info = S.serve_ollama(version, vdir, train_python=self.train_python, base=row["base"] or self.base_model,
                                  base_ollama=self.base_ollama, **kw)
            url = None
        elif method == "hf":
            info = S.start_hf_server(version, vdir, train_python=self.train_python, base=row["base"] or self.base_model,
                                     port=self.hf_port)
            url = info["serve_url"]
        else:
            raise ValueError(f"不支援的部署方式：{method}")
        status = row["status"] if row["status"] in ("promoted", "active", "rejected") else "candidate"
        self.update(version, ollama_model=info["ollama_model"], serve_url=url, served_at=time.time(), status=status)
        check = {}
        if verify:
            from cellgen_platform.agent import ChatClient
            s = self.p.settings
            c = client or ChatClient(url or s.llm_base_url, info["ollama_model"], s.llm_api_key, num_ctx=s.llm_num_ctx,
                                     max_tokens=s.llm_max_tokens)
            try:
                check = S.verify_tool_call(c)
            except Exception as exc:
                check = {"tool_calls_parsed": False, "error": f"{type(exc).__name__}: {exc}"}
            self.update(version, serve_check=check)
        return self.get(version) | {"method": method, **{k: v for k, v in info.items() if k != "ollama_model"}}

    def serve_async(self, version: str, method: str | None = None) -> Job:
        self.get(version)
        return self.jobs.run_thread("serve", lambda job: self.serve(version, method), version=version)

    def evaluate(self, version: str, n: int = 10, **kw) -> dict:
        return evaluate(self.p, version, n, **kw)

    def evaluate_async(self, version: str, n: int = 10, activate_if_pass: bool = False) -> Job:
        self.get(version)

        def body(job):
            out = evaluate(self.p, version, n)
            if activate_if_pass and out["decision"] == "promoted":
                self.activate(version)
                out["activated"] = True
            return out
        return self.jobs.run_thread("eval", body, version=version)


def _train_summary(cfg: dict) -> dict:
    keys = ("steps", "epochs", "lr", "max_seq_len", "batch", "train_seconds", "tokens_per_sec", "peak_vram_gb",
            "first_loss", "final_loss", "data_sha256", "gpu", "created_at")
    return {k: cfg.get(k) for k in keys} | {"records_used": (cfg.get("data_info") or {}).get("used")}


def registry(platform) -> WeightsTier:
    """The platform's weight registry (one per platform; created on first use)."""
    w = getattr(platform, "weights", None)
    if isinstance(w, WeightsTier):
        return w
    w = WeightsTier(platform)
    try:
        platform.weights = w
    except Exception:
        pass
    return w


# ------------------------------------------------------------------ evaluation
def _arm_result(service, eid: str) -> dict:
    ep = service.episode(eid)
    best = service.state(eid)["best_result"]
    ok = ep["status"] == "success" and bool(best and (best.get("verifier") or {}).get("pass"))
    return {"episode": eid, "success": ok, "objective": best["objective"] if ok else None, "status": ep["status"]}


def trained_cells(service, manifest: dict) -> set[tuple]:
    """(preset, cell) of every episode a version was trained on, from its export file."""
    path = Path(manifest.get("path") or "")
    if not path.is_file():
        return set()
    eids = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                eids.add(json.loads(line).get("episode_id"))
    out = set()
    for r in service.db.query("SELECT id, initial_config FROM episodes"):
        if r["id"] in eids:
            cfg = json.loads(r["initial_config"])
            out.add((cfg.get("preset"), cfg.get("cell")))
    return out


def evaluate(platform, version: str, n: int = 10, *, time_limit: int = 60, base_model: str | None = None,
             client_factory=None, agent_factory=None, max_steps: int = 12, budget_s: float | None = None,
             min_tasks: int = 5) -> dict:
    """N held-out test tasks, base model vs the candidate, same agent loop; record the gate decision.

    Gate (not worse than the base): at least ``min_tasks`` finished tasks (or all
    that were asked for), at least one verified success, a verified-success rate
    no lower than the base's, and on tasks both solved it is better at least as
    often as it is worse. ``budget_s``: start no new task after that long.
    """
    from cellgen_platform import datasets as D
    from cellgen_platform import promotions
    from cellgen_platform.agent import ChatClient, LocalAgent

    w = registry(platform)
    row = w.get(version)
    if not row.get("ollama_model"):
        raise ValueError(f"{version} 還沒有部署，請先 serve")
    s = platform.settings
    base_model = base_model or s.llm_model
    tasks = D.agl_tasks(platform.service, split="test")
    if not tasks:
        raise ValueError("沒有 test split 的任務可以評估")
    # The split is by episode, so a test task may use a cell the model was trained on, which
    # would favour the candidate: judge on cells it never saw.
    seen_cells = trained_cells(platform.service, row.get("data_manifest") or {})
    unseen = [t for t in tasks if (t["config"].get("preset"), t["config"].get("cell")) not in seen_cells]
    if not unseen:
        raise ValueError("test split 的 cell 全都在訓練資料裡，沒有公平的題目可以評估")
    tasks, n_seen = unseen[: max(1, int(n))], len(tasks) - len(unseen)

    def make_client(model, url=None):
        if client_factory is not None:
            return client_factory(model)
        return ChatClient(url or s.llm_base_url, model, s.llm_api_key, num_ctx=s.llm_num_ctx, max_tokens=s.llm_max_tokens)

    arms = {"base": make_client(base_model), "candidate": make_client(row["ollama_model"], row.get("serve_url"))}
    per_task, t0 = [], time.time()
    for t in tasks:
        if budget_s and per_task and time.time() - t0 > budget_s:
            break
        cfg = {k: v for k, v in (t["config"] or {}).items() if v is not None}
        cfg["time_limit"] = min(int(cfg.get("time_limit") or time_limit), time_limit)
        res = {"task": t["task"], "config": cfg}
        for arm, client in arms.items():
            eid = platform.service.create_episode(
                task=t["task"], operator="local_model", config=cfg, split="test",
                tags=["eval:weights", f"weights:{version}", f"arm:{arm}"])["id"]
            agent = (agent_factory(platform, client) if agent_factory else
                     LocalAgent(platform.service, platform.knowledge, platform.predictor, client, max_steps=max_steps))
            try:
                agent.run(eid, t["task"])
            except Exception as exc:
                platform.service.close_with_best(eid, f"agent error: {exc}", "local_model")
            res[arm] = _arm_result(platform.service, eid)
        per_task.append(res)
    succ = {a: sum(r[a]["success"] for r in per_task) for a in arms}
    wins = losses = ties = 0
    rel = []
    for r in per_task:
        b, c = r["base"]["objective"], r["candidate"]["objective"]
        if b is None or c is None:
            continue
        if c < b - 1e-9:
            wins += 1
        elif c > b + 1e-9:
            losses += 1
        else:
            ties += 1
        if b:
            rel.append((c - b) / abs(b))
    enough = len(per_task) >= min(int(min_tasks), max(1, int(n)))
    metrics = {"n": len(per_task), "requested": int(n), "test_tasks_on_trained_cells_excluded": n_seen,
               "seconds": round(time.time() - t0), "base_model": base_model, "candidate_model": row["ollama_model"],
               "success": succ, "success_rate": {a: round(succ[a] / len(per_task), 3) for a in arms},
               "paired": {"wins": wins, "losses": losses, "ties": ties,
                          "mean_rel_objective": round(statistics.mean(rel), 4) if rel else None},
               "tasks": per_task}
    passed = enough and succ["candidate"] > 0 and succ["candidate"] >= succ["base"] and wins >= losses
    decision = "promoted" if passed else "rejected"
    reason = (f"成功 {succ['candidate']}/{len(per_task)}（base {succ['base']}），"
              f"同題比較 勝 {wins} 負 {losses} 平 {ties}" + ("" if enough else "；題數太少，不啟用"))
    promotions.record(platform.db, "weights", version, decision, reason,
                      {k: v for k, v in metrics.items() if k != "tasks"})
    status = row["status"] if row["status"] == "active" else decision
    w.update(version, status=status, eval=metrics)
    return {"version": version, "decision": decision, "reason": reason, "metrics": metrics}


# ------------------------------------------------------------------ reading a copy of the live DB
def export_from_copy(db_path: Path, out_root: Path, name: str | None = None, include_recovery: bool = True,
                     engine_src: Path | None = None, netlist_dir: Path | None = None,
                     include_synth: bool = True) -> dict:
    """SFT export from a snapshot of a live database (sqlite backup API), never the live file itself."""
    import sys

    from cellgen_platform import datasets as D
    from cellgen_platform.config import REPO_ROOT
    from cellgen_platform.db import Database
    from cellgen_platform.service import ActionService

    engine_src = Path(engine_src or REPO_ROOT / "engine")
    if str(engine_src) not in sys.path:
        sys.path.insert(0, str(engine_src))
    tmp = Path(tempfile.mkdtemp(prefix="sft-snapshot-"))
    snap = tmp / "episodes.sqlite"
    src = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(snap))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    db = Database(snap)
    try:
        svc = ActionService(db, None, None, engine_src=engine_src,
                            netlist_dir=Path(netlist_dir or Path(db_path).parent / "netlists"), versions={})
        man = D.export_sft(svc, out_root, name=name, include_recovery=include_recovery,
                           include_synth=include_synth)
        man["source_db"] = str(db_path)
        (Path(out_root) / man["name"] / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1),
                                                                     encoding="utf-8")
        return man
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)
