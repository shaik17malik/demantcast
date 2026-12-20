"""One-step local database bootstrap: migrate schema, seed demo data, train & evaluate models."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.config import get_settings
from app.db import get_session_factory, reset_engine
from app.pg_runner import LocalPostgresManager
from app.seed import ensure_seed_and_baseline

logger = logging.getLogger(__name__)


def run_alembic_upgrade(database_url: str) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", database_url)
    os.environ["DATABASE_URL"] = database_url
    command.upgrade(alembic_cfg, "head")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    pg_mgr = LocalPostgresManager(settings.postgres_data_dir)
    uri = pg_mgr.start()
    try:
        reset_engine(uri)
        logger.info("Running Alembic migrations...")
        run_alembic_upgrade(uri)
        SessionLocal = get_session_factory()
        with SessionLocal() as db:
            ensure_seed_and_baseline(db, train_all=True)
        logger.info("Bootstrap complete.")
    finally:
        pg_mgr.stop()


if __name__ == "__main__":
    main()
