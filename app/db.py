"""PostgreSQL database connection, initialization, seeding, and query helpers."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool

from app.config import settings

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

SEED_DEPARTMENTS = [
    {
        "code": "ROADS",
        "name": "Roads & Highways Department",
        "sla_hours": 48,
        "contact_email": "roads-grievance@go24.gov.in",
        "helpline": "1800-240-1001",
        "description": "Handles potholes, broken roads, road cracks, and asphalt resurfacing.",
    },
    {
        "code": "SANITATION",
        "name": "Solid Waste & Sanitation Department",
        "sla_hours": 24,
        "contact_email": "sanitation-grievance@go24.gov.in",
        "helpline": "1800-240-1002",
        "description": "Handles illegal garbage dumps, waste collection delays, and street cleaning.",
    },
    {
        "code": "DRAINAGE",
        "name": "Drainage & Sewerage Department",
        "sla_hours": 12,
        "contact_email": "drainage-grievance@go24.gov.in",
        "helpline": "1800-240-1003",
        "description": "Handles open manholes, sewer overflows, and waterlogging / stormwater drains.",
    },
    {
        "code": "STREETLIGHT",
        "name": "Street Lighting & Electrical Department",
        "sla_hours": 36,
        "contact_email": "lighting-grievance@go24.gov.in",
        "helpline": "1800-240-1004",
        "description": "Handles non-functioning streetlights, exposed poles, and electrical hazards.",
    },
    {
        "code": "WATER",
        "name": "Water Supply & Pipeline Department",
        "sla_hours": 24,
        "contact_email": "water-grievance@go24.gov.in",
        "helpline": "1800-240-1005",
        "description": "Handles pipeline leaks, contaminated water, and supply outages.",
    },
]

SEED_OFFICERS = [
    ("ROADS", "Rajesh Verma", "Senior Executive Engineer (Roads)", "rajesh.verma@go24.gov.in", "+91-98100-11001", "Central Zone"),
    ("ROADS", "Ananya Iyer", "Assistant Road Maintenance Officer", "ananya.iyer@go24.gov.in", "+91-98100-11002", "North Zone"),
    ("ROADS", "Vikram Desai", "Junior Civil Engineer", "vikram.desai@go24.gov.in", "+91-98100-11003", "South Zone"),
    ("SANITATION", "Meera Nair", "Chief Sanitation Inspector", "meera.nair@go24.gov.in", "+91-98100-22001", "Central Zone"),
    ("SANITATION", "Suresh Kulkarni", "Ward Waste Supervisor", "suresh.kulkarni@go24.gov.in", "+91-98100-22002", "North Zone"),
    ("DRAINAGE", "Arjun Reddy", "Emergency Drainage & Manhole Officer", "arjun.reddy@go24.gov.in", "+91-98100-33001", "Central Zone"),
    ("DRAINAGE", "Priya Sharma", "Stormwater & Sewerage Engineer", "priya.sharma@go24.gov.in", "+91-98100-33002", "South Zone"),
    ("STREETLIGHT", "Karthik Menon", "Municipal Electrical Officer", "karthik.menon@go24.gov.in", "+91-98100-44001", "Central Zone"),
    ("WATER", "Deepak Joshi", "Water Distribution Engineer", "deepak.joshi@go24.gov.in", "+91-98100-55001", "Central Zone"),
]

_pool: SimpleConnectionPool | None = None


def ensure_database_exists() -> None:
    """Create the target PostgreSQL database if it does not exist yet."""
    if settings.database_url:
        return
    conn = psycopg2.connect(settings.dsn(dbname_override="postgres"))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (settings.pg_database,))
            exists = cur.fetchone()
            if not exists:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(settings.pg_database)))
    finally:
        conn.close()


def init_pool(minconn: int = 1, maxconn: int = 10) -> SimpleConnectionPool:
    global _pool
    if _pool is None:
        _pool = SimpleConnectionPool(minconn, maxconn, dsn=settings.dsn())
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.closeall()
        _pool = None


@contextmanager
def get_conn() -> Iterator[Any]:
    pool = init_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


@contextmanager
def get_cursor(dict_cursor: bool = True) -> Iterator[Any]:
    with get_conn() as conn:
        factory = RealDictCursor if dict_cursor else None
        with conn.cursor(cursor_factory=factory) as cur:
            yield cur


def init_schema_and_seed() -> None:
    """Apply schema.sql and idempotently seed departments and officers."""
    ensure_database_exists()
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_cursor(dict_cursor=False) as cur:
        cur.execute(schema_sql)

    with get_cursor() as cur:
        dept_ids: dict[str, int] = {}
        for dept in SEED_DEPARTMENTS:
            cur.execute(
                """
                INSERT INTO departments (code, name, sla_hours, contact_email, helpline, description)
                VALUES (%(code)s, %(name)s, %(sla_hours)s, %(contact_email)s, %(helpline)s, %(description)s)
                ON CONFLICT (code) DO UPDATE SET
                    name = EXCLUDED.name,
                    sla_hours = EXCLUDED.sla_hours,
                    contact_email = EXCLUDED.contact_email,
                    helpline = EXCLUDED.helpline,
                    description = EXCLUDED.description
                RETURNING id, code
                """,
                dept,
            )
            row = cur.fetchone()
            dept_ids[row["code"]] = row["id"]

        cur.execute("SELECT COUNT(*) AS cnt FROM officers")
        if cur.fetchone()["cnt"] == 0:
            for dept_code, name, designation, email, phone, zone in SEED_OFFICERS:
                cur.execute(
                    """
                    INSERT INTO officers (department_id, name, designation, email, phone, zone)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (dept_ids[dept_code], name, designation, email, phone, zone),
                )

        # Idempotently seed demo Citizen & Authority accounts for immediate sign-in
        from app.services.auth import hash_password

        citizen_pw = hash_password("Citizen@123")
        officer_pw = hash_password("Officer@123")

        cur.execute(
            """
            INSERT INTO users (full_name, email, phone, password_hash, role, officer_id)
            VALUES (%s, %s, %s, %s, 'CITIZEN', NULL)
            ON CONFLICT (email) DO NOTHING
            """,
            ("Aarav Sharma", "citizen@go24.gov.in", "+91-98765-00001", citizen_pw),
        )

        cur.execute("SELECT id, name, email, phone FROM officers ORDER BY id ASC")
        for off in cur.fetchall():
            cur.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role, officer_id)
                VALUES (%s, %s, %s, %s, 'AUTHORITY', %s)
                ON CONFLICT (email) DO NOTHING
                """,
                (off["name"], off["email"], off["phone"], officer_pw, off["id"]),
            )


def db_healthcheck() -> tuple[bool, str]:
    try:
        with get_cursor() as cur:
            cur.execute("SELECT version() AS ver")
            row = cur.fetchone()
            return True, row["ver"]
    except Exception as exc:
        return False, str(exc)
