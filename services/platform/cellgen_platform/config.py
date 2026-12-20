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
