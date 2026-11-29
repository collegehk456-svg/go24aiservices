"""Automated department and responsible officer routing service."""

from __future__ import annotations

from typing import Any

CATEGORY_TO_DEPT_CODE: dict[str, str] = {
    "pothole": "ROADS",
    "broken road": "ROADS",
    "road crack": "ROADS",
    "garbage dump": "SANITATION",
    "open manhole": "DRAINAGE",
    "waterlogging": "DRAINAGE",
    "streetlight": "STREETLIGHT",
    "water_supply": "WATER",
    "other": "ROADS",
}


def resolve_department_code(issue_category: str) -> str:
    normalized = (issue_category or "").strip().lower()
    return CATEGORY_TO_DEPT_CODE.get(normalized, "ROADS")


def identify_department_and_officer(
    cur: Any,
    issue_category: str,
    zone: str = "Central Zone",
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Identify the responsible department and least-loaded zone-matched officer from PostgreSQL."""
    dept_code = resolve_department_code(issue_category)
    cur.execute(
        """
        SELECT id, code, name, sla_hours, contact_email, helpline, description
        FROM departments
        WHERE code = %s
        """,
        (dept_code,),
    )
    department = cur.fetchone()
    if not department:
        cur.execute(
            """
            SELECT id, code, name, sla_hours, contact_email, helpline, description
            FROM departments
            ORDER BY id ASC
            LIMIT 1
            """
        )
        department = cur.fetchone()

    # Prefer available officer matching the zone, with fewest active complaints
    cur.execute(
        """
        SELECT o.id, o.department_id, o.name, o.designation, o.email, o.phone, o.zone, o.is_available,
               COUNT(c.id) FILTER (WHERE c.status NOT IN ('RESOLVED', 'REJECTED')) AS active_load,
               CASE WHEN LOWER(o.zone) = LOWER(%s) THEN 0 ELSE 1 END AS zone_priority
        FROM officers o
        LEFT JOIN complaints c ON c.assigned_officer_id = o.id
        WHERE o.department_id = %s AND o.is_available = TRUE
        GROUP BY o.id
        ORDER BY zone_priority ASC, active_load ASC, o.id ASC
        LIMIT 1
        """,
        (zone or "Central Zone", department["id"]),
    )
    officer = cur.fetchone()
    return dict(department), (dict(officer) if officer else None)
