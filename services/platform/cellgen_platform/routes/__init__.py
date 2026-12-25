"""Endpoint packages, one module each, mounted under ``/api/platform``.

Each module defines ``router = APIRouter()`` (no prefix: the parent adds
``/api/platform``) and is included by ``cellgen_platform.router`` at import.
A module may also define ``root_router`` for paths that must sit at the
server root (A2A's ``/.well-known/agent-card.json``); the API app mounts it.
A new package of endpoints is a new file here: nobody else's file changes.
"""

from __future__ import annotations

import importlib
import pkgutil

from fastapi import APIRouter


def include_all(parent: APIRouter, root: APIRouter | None = None) -> list[str]:
    names = []
    for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if m.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        parent.include_router(mod.router)
        if root is not None and getattr(mod, "root_router", None) is not None:
            root.include_router(mod.root_router)
        names.append(m.name)
    return names
