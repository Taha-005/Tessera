"""Builds the FastAPI app.

Run (from this folder):  .venv\\Scripts\\python -m uvicorn api.main:create_app --factory --port 8000
If frontend/dist exists (npm run build), the UI is served from the same address.
The workspace lives in the database (TESSERA_DB, db/store.py): one entry per term, the current term's is shown.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import IO

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from agent.llm import OpenRouterLLM
from api.cards import router as cards_router
from api.db_routes import router as db_router
from api.db_routes import workspace_headers
from api.routes import router
from api.assistant import router as assistant_router
from api.planning import router as planning_router
from api.upload import router as upload_router
from api.workspace import ROOT
from db.engine import app_mode, db_path
from db.store import DbStore
from db.workspace import Stale


_HELD: dict[str, IO] = {}


class SecondBackend(RuntimeError):
    pass


def hold_backend_lock() -> None:
    """One backend per database. A second one (e.g. an old process left running) writes the same workspace, so
    every save from the page is answered 409 "stale". Locks <db>.lock for the life of this process."""
    path = str(db_path().with_suffix(".lock"))
    if path in _HELD:
        return
    f = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise SecondBackend(f"another Tessera backend is already using {db_path()}: stop it first") from None
    _HELD[path] = f


def create_app(workspace_path: str | Path | None = None,
               llm_factory: Callable[[], object] | None = None) -> FastAPI:
    # workspace_path is no longer used (the workspace is in the database); kept so callers need not change.
    hold_backend_lock()
    app = FastAPI(title="Tessera", version="0.1.0")
    app.state.mode = app_mode()
    app.state.store = DbStore()
    app.state.llm_factory = llm_factory or OpenRouterLLM
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["X-Workspace-Version", "X-Workspace-Term"])
    app.middleware("http")(workspace_headers)
    app.add_exception_handler(Stale, lambda _req, e: JSONResponse({"detail": str(e)}, status_code=409))
    app.include_router(router)
    app.include_router(cards_router)
    app.include_router(upload_router)
    app.include_router(planning_router)
    app.include_router(assistant_router)
    app.include_router(db_router)
    dist = ROOT / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app
