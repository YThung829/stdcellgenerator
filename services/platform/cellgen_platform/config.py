"""Platform settings, read from ``CELLGEN_*`` environment variables.

Everything has a working default for a single-user local install: data lives
under ``<repo>/data/platform``, the engine is the repo's own ``engine/``, and
the local model is the Ollama instance on this machine.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _env(name: str, default: str) -> str:
    return os.environ.get(f"CELLGEN_{name}", default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("PLATFORM_DATA", str(REPO_ROOT / "data" / "platform"))))
    engine_src: Path = field(default_factory=lambda: Path(_env("ENGINE_SRC", str(REPO_ROOT / "engine"))))
    # Ollama's OpenAI-compatible endpoint. Agent Lightning's gateway, when a
    # rollout is being trained, is substituted through AGL_OPENAI_BASE_URL.
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "http://localhost:11434/v1"))
    llm_model: str = field(default_factory=lambda: _env("AGENT_MODEL", "qwen3:8b"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "ollama"))
    # Ollama loads models with a 4096-token context by default; the tool list
    # alone is ~3.5k tokens, so the prompt would be silently truncated. Only
    # Ollama's native API accepts num_ctx, so the client uses it when it can.
    llm_num_ctx: int = field(default_factory=lambda: int(_env("LLM_NUM_CTX", "16384")))
    # Longest reply. Normal ones stay under ~3,500 tokens; without a limit a model that
    # loops while thinking runs until the 10-minute timeout.
    llm_max_tokens: int = field(default_factory=lambda: int(_env("LLM_MAX_TOKENS", "8192")))
    # The LLM reflector costs a model call per episode; off by default so the
    # knowledge loop never competes with other GPU work unless asked to.
    llm_reflector: bool = field(default_factory=lambda: _env("LLM_REFLECTOR", "0") == "1")
    # ACE: one reflection round under-extracts, many degrade.
    reflector_rounds: int = field(default_factory=lambda: int(_env("REFLECTOR_ROUNDS", "2")))
    default_time_limit: int = field(default_factory=lambda: int(_env("DEFAULT_TIME_LIMIT", "60")))
    default_seed: int = field(default_factory=lambda: int(_env("DEFAULT_SEED", "32")))
    # Explicit brain: a strategy needs this many helpful observations before
    # it is promoted out of `candidate` and shown to the agent.
    playbook_threshold: int = field(default_factory=lambda: int(_env("PLAYBOOK_THRESHOLD", "3")))
    # Implicit brain: minimum samples before the effect predictor is trained.
    predictor_min_samples: int = field(default_factory=lambda: int(_env("PREDICTOR_MIN_SAMPLES", "30")))
    explore_epsilon: float = field(default_factory=lambda: float(_env("EXPLORE_EPSILON", "0.1")))
    drc_deck: str = field(default_factory=lambda: _env("DRC_DECK", ""))
    max_parallel_solves: int = field(default_factory=lambda: int(_env("MAX_PARALLEL_SOLVES", "2")))
    # [flywheel] orchestrator triggers (closed episodes) and switches. FLYWHEEL_AUTO:
    # "1" run queued stages in a background thread, "0" only on tick, "" = on for the
    # main store only: data/platform, or the folder CELLGEN_PLATFORM_DATA names (set 0 for a copy).
    flywheel_auto: str = field(default_factory=lambda: _env("FLYWHEEL_AUTO", ""))
    flywheel_reflect: bool = field(default_factory=lambda: _env("FLYWHEEL_REFLECT", "0") == "1")
    flywheel_precision_every: int = field(default_factory=lambda: int(_env("FLYWHEEL_PRECISION_EVERY", "10")))
    flywheel_predictor_every: int = field(default_factory=lambda: int(_env("FLYWHEEL_PREDICTOR_EVERY", "1")))
    flywheel_check_every: int = field(default_factory=lambda: int(_env("FLYWHEEL_CHECK_EVERY", "25")))
    flywheel_precision_limit: int = field(default_factory=lambda: int(_env("FLYWHEEL_PRECISION_LIMIT", "1")))
    flywheel_probe_states: int = field(default_factory=lambda: int(_env("FLYWHEEL_PROBE_STATES", "3")))
    flywheel_reflect_limit: int = field(default_factory=lambda: int(_env("FLYWHEEL_REFLECT_LIMIT", "5")))
    night_dir: Path = field(default_factory=lambda: Path(_env("NIGHT_DIR", str(REPO_ROOT / "data" / "night"))))
    # [operator] agent protocols. A2A callers act as cloud_model (no confidential
    # data) unless A2A_TRUSTED=1; A2A_URL is what the agent card advertises.
    a2a_trusted: bool = field(default_factory=lambda: _env("A2A_TRUSTED", "0") == "1")
    a2a_url: str = field(default_factory=lambda: _env("A2A_URL", "http://localhost:8000/api/platform/a2a"))
    a2a_block_timeout: float = field(default_factory=lambda: float(_env("A2A_BLOCK_TIMEOUT", "600")))
    # Early-abandon guard: finishes pushed back while nothing is verified (0 = off).
    agent_nudges: int = field(default_factory=lambda: int(_env("AGENT_NUDGES", "2")))
    # [implicit] predictor gate: retrain after this many new samples; a candidate
    # replaces the active version only if no worse on held-out episodes (a hash of
    # the episode id picks PREDICTOR_HOLDOUT of them): rank accuracy >= active - tol
    # and feasibility Brier <= active + tol.
    predictor_retrain_every: int = field(default_factory=lambda: int(_env("PREDICTOR_RETRAIN_EVERY", "20")))
    predictor_gate_tol: float = field(default_factory=lambda: float(_env("PREDICTOR_GATE_TOL", "0.01")))
    predictor_holdout_frac: float = field(default_factory=lambda: float(_env("PREDICTOR_HOLDOUT", "0.2")))
    # [explicit] KNS P7 precision gate: an action entry is promoted (VERIFIED) only with at
    # least PRECISION_MIN_SUPPORT trials and a 95% Wilson lower bound (raw ratio when
    # PRECISION_LOWER_BOUND=0) on its verified precision >= PRECISION_MIN.
    precision_gate: bool = field(default_factory=lambda: _env("PRECISION_GATE", "1") == "1")
    precision_min_support: int = field(default_factory=lambda: int(_env("PRECISION_MIN_SUPPORT", "5")))
    precision_min: float = field(default_factory=lambda: float(_env("PRECISION_MIN", "0.8")))
    precision_lower_bound: bool = field(default_factory=lambda: _env("PRECISION_LOWER_BOUND", "1") == "1")
    # [weights] QLoRA runs in a separate GPU env (torch, peft, bitsandbytes); serving is an
    # Ollama model merged from it, with WEIGHTS_BASE_OLLAMA's tokenizer and template (or "hf":
    # a server on WEIGHTS_HF_PORT). The env scripts/setup-train-env.ps1 makes wins over KNS's.
    weights_train_python: str = field(default_factory=lambda: _env("WEIGHTS_TRAIN_PYTHON", str(next(
        (p for p in [REPO_ROOT / ".venv-train" / "Scripts" / "python.exe"] if p.is_file()),
        r"D:\kns-core\.venv-train\Scripts\python.exe"))))
    weights_base_model: str = field(default_factory=lambda: _env("WEIGHTS_BASE_MODEL", "Qwen/Qwen3-8B"))
    weights_base_ollama: str = field(default_factory=lambda: _env("WEIGHTS_BASE_OLLAMA", "qwen3:8b"))
    weights_serve: str = field(default_factory=lambda: _env("WEIGHTS_SERVE", "ollama"))
    weights_hf_port: int = field(default_factory=lambda: int(_env("WEIGHTS_HF_PORT", "8011")))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "episodes.sqlite"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def wiki_dir(self) -> Path:
        return self.data_dir / "wiki"

    @property
    def netlist_dir(self) -> Path:
        return self.data_dir / "netlists"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    def __post_init__(self) -> None:
        # Absolute: the engine subprocess runs from the engine directory.
        self.data_dir = self.data_dir.resolve()
        self.engine_src = self.engine_src.resolve()

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.runs_dir, self.wiki_dir, self.netlist_dir,
                  self.models_dir, self.exports_dir):
            d.mkdir(parents=True, exist_ok=True)


def engine_version(engine_src: Path) -> str:
    """The engine's git commit, recorded on every episode for staleness checks."""
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=engine_src,
                             capture_output=True, text=True, timeout=5)
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=engine_src,
                               capture_output=True, text=True, timeout=5)
        rev = out.stdout.strip() or "unknown"
        return rev + ("+dirty" if dirty.stdout.strip() else "")
    except Exception:
        return "unknown"


settings = Settings()
