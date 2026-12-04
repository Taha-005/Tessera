"""Builds the FastAPI app.

Run (from this folder):  .venv\\Scripts\\python -m uvicorn api.main:create_app --factory --port 8000
If frontend/dist exists (npm run build), the UI is served from the same address.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from agent.llm import OpenRouterLLM
from api.cards import router as cards_router
from api.db_routes import router as db_router
from api.routes import router
from api.assistant import router as assistant_router
from api.planning import router as planning_router
from api.upload import router as upload_router
from api.workspace import ROOT, Store


def create_app(workspace_path: str | Path | None = None,
               llm_factory: Callable[[], object] | None = None) -> FastAPI:
    app = FastAPI(title="Tessera", version="0.1.0")
    app.state.store = Store(workspace_path or os.environ.get("TESSERA_WORKSPACE") or ROOT / "workspace.json")
    app.state.llm_factory = llm_factory or OpenRouterLLM
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])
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
