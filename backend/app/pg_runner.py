"""Local PostgreSQL server lifecycle helper using pgserver for zero-install local runs."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import pgserver

logger = logging.getLogger(__name__)


class LocalPostgresManager:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.server = None
        self.uri: str | None = None

    def start(self) -> str:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Starting local PostgreSQL server at %s", self.data_dir)
        self.server = pgserver.get_server(str(self.data_dir))
        raw_uri = self.server.get_uri()
        self.uri = raw_uri.replace("postgresql://", "postgresql+psycopg://", 1)
        os.environ["DATABASE_URL"] = self.uri
        return self.uri

    def stop(self) -> None:
        if self.server is not None:
            logger.info("Stopping local PostgreSQL server")
            self.server.cleanup()
            self.server = None
