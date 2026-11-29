"""Initialize PostgreSQL database, apply schema.sql, and seed departments/officers."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import db_healthcheck, init_schema_and_seed  # noqa: E402


def main() -> None:
    print("Initializing PostgreSQL schema and seed data...")
    init_schema_and_seed()
    ok, info = db_healthcheck()
    if ok:
        print(f"PostgreSQL initialized successfully: {info}")
    else:
        print(f"PostgreSQL healthcheck failed: {info}")
        sys.exit(1)


if __name__ == "__main__":
    main()
