"""Composition root: builds every platform component and wires the loops.

    ActionService --(episode closes)--> Knowledge.ingest     (context-layer RL)
    ActionService.query_knowledge   --> Knowledge.query
    ActionService.predict_effects   --> EffectPredictor.rank  (recommendation layer)
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from loguru import logger

from cellgen_platform.agent import AgentManager, ChatClient
from cellgen_platform.algebra import AlgebraLibrary
from cellgen_platform.blocks import BlockLibrary
from cellgen_platform.config import Settings, engine_version
from cellgen_platform.db import Database
from cellgen_platform.explore import JobManager
from cellgen_platform.knowledge import Knowledge
from cellgen_platform.predictor import EffectPredictor
from cellgen_platform.runner import SolverRunner
from cellgen_platform.service import ActionService

PLATFORM_VERSION = "0.1.0"


class Platform:
    def __init__(self, settings: Settings, artifacts: Callable[[], list[dict]] | None = None,
                 runner: SolverRunner | None = None):
        settings.ensure_dirs()
        # Solver subprocesses inherit this: on a non-UTF-8 Windows locale
        # (cp950) the engine's log and result files otherwise fail to decode.
        os.environ.setdefault("PYTHONUTF8", "1")
        self.settings = settings
        self.db = Database(settings.db_path)
        self.engine_version = engine_version(settings.engine_src)
        self.runner = runner or SolverRunner(settings.engine_src, settings.runs_dir, settings.netlist_dir,
                                             settings.max_parallel_solves)
        self.algebra = AlgebraLibrary(self.db, settings.engine_src, settings.data_dir,
                                      settings.engine_src.parent / "tools" / "constraint-algebra" / "coverage.json")
        self.blocks = BlockLibrary([settings.engine_src / "plugins" / "examples",
                                    settings.data_dir / "blocks"], artifacts, algebra=self.algebra)
        versions = {"platform": PLATFORM_VERSION, "engine": self.engine_version,
                    "constraint_model": self.engine_version, "verifier": 1, "features": 1}
        self.service = ActionService(
            self.db, self.runner, self.blocks, engine_src=settings.engine_src,
            netlist_dir=settings.netlist_dir, versions=versions,
            defaults={"time_limit": settings.default_time_limit, "seed": settings.default_seed},
            drc_deck=settings.drc_deck)
        llm = self.chat_client().complete if settings.llm_reflector else None
        self.knowledge = Knowledge(self.db, settings.wiki_dir, threshold=settings.playbook_threshold,
                                   engine_version=self.engine_version, llm=llm,
                                   reflector_rounds=settings.reflector_rounds)
        self.predictor = EffectPredictor(self.db, settings.models_dir, settings.predictor_min_samples)
        self.agents = AgentManager()
        self.jobs = JobManager()

        self.service.on_finish.append(lambda eid: self.knowledge.ingest(eid, self.service))
        self.service.compose_block = lambda spec, replaces, operator, eid: self.algebra.compose(
            spec, author=operator, replaces=replaces, episode_id=eid)
        self.service.knowledge_query = lambda q, n, st: self.knowledge.query(q, n, st)
        self.service.effect_predictor = lambda st, opts: self.predictor.rank(st, opts)
        try:
            self.knowledge.bootstrap(self.rules(), self.blocks.list())
            self._algebra_pages()
        except Exception:
            logger.exception("knowledge bootstrap failed; continuing without seeded pages")

    def _algebra_pages(self) -> None:
        """The algebra's own docs become wiki pages, so agents can retrieve how to compose."""
        root = self.settings.engine_src.parent
        for rel, src in (("algebra/README.md", self.settings.engine_src / "src" / "cellgen" / "algebra" / "README.md"),
                         ("algebra/coverage.md", root / "tools" / "constraint-algebra" / "README.md")):
            if src.is_file():
                self.knowledge._ensure_page(rel, f"# {rel}\n\n(Human notes go above the generated block.)\n")
                self.knowledge._set_auto(rel, src.read_text(encoding="utf-8"))
        self.knowledge.reindex()

    def chat_client(self, model: str | None = None) -> ChatClient:
        s = self.settings
        return ChatClient(s.llm_base_url, model or s.llm_model, s.llm_api_key, num_ctx=s.llm_num_ctx)

    def rules(self) -> list[dict]:
        try:
            from src.cellgen.plugins import builtins as builtin_registry
            return builtin_registry.catalogue()
        except Exception as exc:
            logger.warning(f"engine built-in catalogue unavailable: {exc}")
            return []

    def presets(self) -> list[str]:
        return sorted(p.stem for p in (self.settings.engine_src / "input" / "presets").glob("*.mk"))

    def cells(self, preset: str, netlist_id: str | None = None) -> list[dict]:
        from cellgen_platform.features import netlist_stats
        if netlist_id:
            path = self.settings.netlist_dir / f"{netlist_id}.cdl"
        else:
            cfg = {"preset": preset}
            path = self.service._cdl_path(cfg)
        import re
        text = Path(path).read_text(encoding="utf-8", errors="replace") if path and Path(path).is_file() else ""
        names = re.findall(r"^\.SUBCKT\s+(\S+)", text, re.MULTILINE | re.IGNORECASE)
        return [{"cell": n, **netlist_stats(str(path), n)} for n in names]
