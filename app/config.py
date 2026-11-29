"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    pg_host: str = os.getenv("PGHOST", "localhost")
    pg_port: int = int(os.getenv("PGPORT", "5432"))
    pg_database: str = os.getenv("PGDATABASE", "go24_complaints")
    pg_user: str = os.getenv("PGUSER", "postgres")
    pg_password: str = os.getenv("PGPASSWORD", "postgres")
    database_url: str = os.getenv("DATABASE_URL", "")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    app_host: str = os.getenv("APP_HOST", "127.0.0.1")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    upload_dir: Path = BASE_DIR / os.getenv("UPLOAD_DIR", "uploads")
    model_path: Path = BASE_DIR / "models" / "civic_issue_model.joblib"
    metrics_path: Path = BASE_DIR / "models" / "metrics.json"

    def dsn(self, dbname_override: str | None = None) -> str:
        if self.database_url and dbname_override is None:
            return self.database_url
        db = dbname_override or self.pg_database
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={db} "
            f"user={self.pg_user} password={self.pg_password} connect_timeout=3"
        )


settings = Settings()
settings.upload_dir.mkdir(parents=True, exist_ok=True)
