from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from app.config import get_settings
from app.db import get_engine, get_session_factory
from app.models import ForecastRun, ModelVersion, User
from app.seed import seed_database
from app.ml.pipeline import run_forecast_job, train_and_evaluate_models

logger = logging.getLogger(__name__)


def run_migrations() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(alembic_cfg, "head")


def upgrade_user_roles() -> None:
    """Upgrade existing PostgreSQL role checks and migrate Planner accounts to Analyst."""
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        return

    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"))
        connection.execute(text("UPDATE users SET role = 'analyst' WHERE role = 'planner'"))
        connection.execute(
            text(
                "ALTER TABLE users ADD CONSTRAINT ck_users_role "
                "CHECK (role IN ('admin', 'analyst', 'viewer'))"
            )
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    settings = get_settings()

    logger.info("Applying database migrations...")
    run_migrations()
    upgrade_user_roles()

    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        logger.info("Seeding DemandCast demo data...")
        seed_database(db, train_models=False)

        active = db.scalar(
            select(ModelVersion)
            .where(ModelVersion.status == "active")
            .order_by(ModelVersion.id.desc())
            .limit(1)
        )
        artifact_ok = bool(
            active
            and active.artifact_path
            and Path(active.artifact_path).is_file()
        )

        # Render's free filesystem is ephemeral. Rebuild a lightweight baseline checkpoint
        # when the service is deployed or restarted and the prior artifact is missing.
        if not artifact_ok:
            if active is not None:
                active.status = "retired"
                db.commit()
            logger.info("Building seasonal-naive baseline model...")
            train_and_evaluate_models(
                db,
                model_names=["seasonal_naive"],
                activate_best_if_none=True,
            )
            active = db.scalar(
                select(ModelVersion)
                .where(ModelVersion.status == "active")
                .order_by(ModelVersion.id.desc())
                .limit(1)
            )

        if active is not None:
            published_for_active = db.scalar(
                select(ForecastRun.id)
                .where(
                    ForecastRun.status == "published",
                    ForecastRun.model_version_id == active.id,
                )
                .limit(1)
            )
            if published_for_active is None:
                admin = db.scalar(select(User).where(User.email == settings.demo_admin_email))
                logger.info("Publishing initial 14-day baseline forecast...")
                run_forecast_job(
                    db,
                    horizon_days=14,
                    created_by_id=admin.id if admin else None,
                )

    logger.info("DemandCast bootstrap completed.")


if __name__ == "__main__":
    main()
