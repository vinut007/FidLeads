"""FIDLEADS API — FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import api_router
from app.core.config import settings
from app.core.errors import register_exception_handlers

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.core.database import SessionLocal, engine
    from app.models import Base
    from app.services.billing import seed_plans

    # Dev convenience: create tables if they don't exist (Alembic owns prod migrations).
    Base.metadata.create_all(engine)
    # Safety net for DBs created before a column existed (no migrations run).
    from app.core.migrations import ensure_schema

    ensure_schema(engine)
    db = SessionLocal()
    try:
        seed_plans(db)
        # Flag allowlisted admin emails (e.g. Vinutnaik60@gmail.com) as admin.
        from app.services.admin import seed_admin

        seed_admin(db)

        # In-process background jobs die with the process. Never leave a
        # previous deploy's job advertised as `running` forever.
        from app.engine.job_manager import recover_interrupted_jobs

        interrupted = recover_interrupted_jobs(db)
        if interrupted:
            logger.warning(
                "Recovered %d interrupted job(s) as failed at startup.",
                interrupted,
            )
    finally:
        db.close()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="FIDLEADS API",
        description=(
            "Business Intelligence, Lead Generation and Data Automation platform. "
            "All processing runs through the reusable operation pipeline engine."
        ),
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health", tags=["System"])
    def health() -> dict:
        from app.core.rate_limit import rate_limiter

        return {
            "status": "ok",
            "env": settings.ENV,
            "rate_limit_backend": rate_limiter.backend,
            "payments_configured": settings.payments_configured,
        }

    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """Serve the built React app from the API process (single origin).

    Enabled only when FRONTEND_DIST points at a real directory, so
    development and the test suite are unaffected. Registered last, so
    every API/docs/health route keeps priority and unknown /api/* paths
    still return 404 instead of the SPA shell.
    """
    if not settings.FRONTEND_DIST:
        return
    dist = Path(settings.FRONTEND_DIST).resolve()
    if not dist.is_dir():
        logger.warning(
            "FRONTEND_DIST=%s does not exist; static frontend not served.",
            settings.FRONTEND_DIST,
        )
        return

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if full_path:
            candidate = (dist / full_path).resolve()
            try:
                candidate.relative_to(dist)  # path-traversal guard
            except ValueError:
                raise HTTPException(status_code=404, detail="Not Found")
            if candidate.is_file():
                return FileResponse(candidate)
        index = dist / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=404, detail="Not Found")
        # The shell must never be cached: asset URLs inside it are hashed.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
