"""The constraint block library: every plugin that can be mounted on a model.

Blocks come from two places, both read live (no second list to maintain):

* ``engine/plugins/examples/*.py`` and any extra block directories, and
* artifacts exported from the development zone (sandbox -> artifact), read
  through the API's store.

A block is identified by its ``@constraint(id=...)``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from cellgen_platform.actions import ActionError
from cellgen_platform.modelconfig import Block

_ID = re.compile(r"@constraint\(\s*(?:[^)]*?\b)?id\s*=\s*[\"']([^\"']+)[\"']", re.DOTALL)
_DESC = re.compile(r"description\s*=\s*(?:\(\s*)?[\"']([^\"']+)[\"']", re.DOTALL)
_STAGE = re.compile(r"stage\s*=\s*[\"']([^\"']+)[\"']")


def scan_source(source: str) -> list[dict]:
    out = []
    for m in _ID.finditer(source):
        tail = source[m.start(): m.start() + 1500]
        desc = _DESC.search(tail)
        stage = _STAGE.search(tail)
        out.append({"id": m.group(1), "description": desc.group(1) if desc else "",
                    "stage": stage.group(1) if stage else ""})
    return out


class BlockLibrary:
    def __init__(self, dirs: list[Path], artifacts: Callable[[], list[dict]] | None = None):
        self.dirs = dirs
        self.artifacts = artifacts or (lambda: [])

    def list(self) -> list[dict]:
        out: dict[str, dict] = {}
        for d in self.dirs:
            for path in sorted(Path(d).glob("*.py")):
                source = path.read_text(encoding="utf-8", errors="replace")
                for info in scan_source(source):
                    out[info["id"]] = {**info, "origin": f"file:{path.name}", "path": path.name,
                                       "source": source, "artifact_id": None}
        try:
            arts = self.artifacts()
        except Exception:
            arts = []
        for art in arts:
            for plugin in art.get("plugins", []):
                for info in scan_source(plugin.get("source", "")):
                    out[info["id"]] = {**info, "origin": f"artifact:{art.get('name', art.get('_id'))}",
                                       "path": Path(plugin["path"]).name, "source": plugin["source"],
                                       "artifact_id": art.get("_id")}
        return sorted(out.values(), key=lambda b: b["id"])

    def resolve(self, block_id: str) -> Block:
        for b in self.list():
            if b["id"] == block_id:
                return Block(id=b["id"], source=b["source"], path=b["path"], artifact_id=b["artifact_id"])
        raise ActionError(f"unknown block {block_id!r}")
