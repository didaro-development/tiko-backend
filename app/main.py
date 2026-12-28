"""Tiko API application entrypoint."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .db import init_db
from .routers import (
    analytics,
    auth,
    goals,
    habits,
    life_sides,
    routines,
    shares,
    sync,
    tasks,
    workspaces,
)
from .tokens import load_secret


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title="Tiko API",
        version="0.2.0",
        description="Backend for Tiko: accounts, workspaces, tasks, goals, habits, routines, sync, analytics and MCP.",
        lifespan=lifespan,
    )
    application.state.secret = load_secret()
    application.state.token_ttl = int(os.getenv("TIKO_TOKEN_TTL", str(60 * 60 * 24 * 30)))

    origins = os.getenv("TIKO_CORS_ORIGINS", "*").split(",")
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in origins if o.strip()],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/api/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok", "service": "tiko", "version": "0.2.0"}

    application.include_router(auth.router)
    application.include_router(workspaces.router)
    application.include_router(shares.router)
    application.include_router(tasks.router)
    application.include_router(life_sides.router)
    application.include_router(goals.router)
    application.include_router(habits.router)
    application.include_router(routines.router)
    application.include_router(analytics.router)
    application.include_router(sync.router)

    try:
        from .mcp_server import mcp

        application.mount("/mcp", mcp.streamable_http_app())
    except ImportError:
        pass

    return application


app = create_app()
