from pathlib import Path
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "DemandCast"
    app_env: str = "development"
    log_level: str = "INFO"

    auth_secret_key: str = "demandcast-dev-secret-change-in-production-min-32-chars"
    access_token_expire_minutes: int = 60

    database_url: str = "postgresql+psycopg://demandcast:demandcast@127.0.0.1:5432/demandcast"
    test_database_url: str = "postgresql+psycopg://demandcast:demandcast@127.0.0.1:5433/demandcast_test"
    use_pgserver: bool = False

    artifact_dir: str = str(ROOT_DIR / "storage" / "artifacts")
    postgres_data_dir: str = str(ROOT_DIR / "storage" / "postgres")

    enable_embedded_worker: bool = True
    worker_poll_interval_seconds: float = 1.0

    default_wmape_drift_threshold: float = 0.22
    default_drift_z_threshold: float = 2.5
    default_retrain_cooldown_hours: int = 24

    demo_admin_email: str = "admin@demandcast.local"
    demo_admin_password: str = "AdminDemo!2026"
    # Legacy Planner credentials are retained only to migrate existing demo users.
    demo_planner_email: str = "planner@demandcast.local"
    demo_planner_password: str = "PlannerDemo!2026"
    demo_analyst_email: str = "analyst@demandcast.local"
    demo_analyst_password: str = "AnalystDemo!2026"
    demo_viewer_email: str = "viewer@demandcast.local"
    demo_viewer_password: str = "ViewerDemo!2026"

    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173"

    @property
    def artifact_path(self) -> Path:
        p = Path(self.artifact_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
