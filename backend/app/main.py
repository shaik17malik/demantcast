from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Base, check_db_ready, get_db, get_engine, get_session_factory, reset_engine
from app.models import User
from app.routers import auth, forecasts, imports, inventory, models
from app.seed import seed_database
from app.worker import EmbeddedWorkerThread

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    pg_manager = None
    worker_thread = None

    if settings.use_pgserver:
        from app.pg_runner import LocalPostgresManager

        pg_manager = LocalPostgresManager(settings.postgres_data_dir)
        uri = pg_manager.start()
        reset_engine(uri)
        Base.metadata.create_all(bind=get_engine())
        session_factory = get_session_factory()
        with session_factory() as db:
            has_user = db.scalar(select(User.id).limit(1))
            if has_user is None:
                logger.info("Empty database detected — seeding initial DemandCast data & models...")
                seed_database(db, train_models=True)

    if settings.enable_embedded_worker:
        worker_thread = EmbeddedWorkerThread(poll_interval=settings.worker_poll_interval_seconds)
        worker_thread.start()

    try:
        yield
    finally:
        if worker_thread is not None:
            worker_thread.stop()
        if pg_manager is not None:
            pg_manager.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="DemandCast API",
        version="1.0.0",
        description="Multi-Horizon Demand Forecasting & Inventory Intelligence Platform",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(forecasts.router)
    app.include_router(inventory.router)
    app.include_router(imports.router)
    app.include_router(models.router)

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "service": settings.app_name}

    @app.get("/ready", tags=["system"])
    def ready(db: Session = Depends(get_db)) -> dict:
        check_db_ready(db)
        return {"status": "ready", "database": "connected"}

    return app


app = create_app()
