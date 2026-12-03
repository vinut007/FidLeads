"""FIDLEADS API — FastAPI application entrypoint."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.core.config import settings
from app.core.errors import register_exception_handlers


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.core.database import SessionLocal, engine
    from app.models import Base
    from app.services.billing import seed_plans

    # Dev convenience: create tables if they don't exist (Alembic owns prod migrations).
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_plans(db)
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

    return app


app = create_app()
