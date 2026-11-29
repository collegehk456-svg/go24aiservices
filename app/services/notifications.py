"""Officer notification dispatch and PostgreSQL audit logging service."""

from __future__ import annotations

from typing import Any


def notify_officer(
    cur: Any,
    complaint_id: int,
    tracking_code: str,
    issue_category: str,
    severity: str,
    zone: str,
    address: str,
    evidence_status: str,
    department: dict[str, Any],
    officer: dict[str, Any],
) -> list[dict[str, Any]]:
    """Log immediate notifications across IN_APP_ALERT and EMAIL_DISPATCH channels."""
    subject = f"[GO 24 {severity}] New {issue_category.title()} Complaint ({tracking_code})"
    location_text = address.strip() if address and address.strip() else zone
    body = (
        f"Dear {officer['name']} ({officer['designation']}),\n"
        f"A new civic complaint {tracking_code} has been automatically assigned to {department['name']}.\n"
        f"- Issue: {issue_category.title()} | Severity: {severity}\n"
        f"- Zone / Location: {zone} ({location_text})\n"
        f"- AI Evidence Verification: {evidence_status}\n"
        f"- Target SLA: {department['sla_hours']} hours\n"
        f"Please review and update status in the Unified GO 24 Officer Command Center."
    )

    channels = [
        ("IN_APP_ALERT", officer["email"]),
        ("EMAIL_SMS_GATEWAY", f"{officer['email']} / {officer['phone']}"),
    ]
    created: list[dict[str, Any]] = []
    for channel, recipient in channels:
        cur.execute(
            """
            INSERT INTO officer_notifications
                (complaint_id, officer_id, channel, recipient, subject, message, delivery_status)
            VALUES (%s, %s, %s, %s, %s, %s, 'SENT')
            RETURNING id, complaint_id, officer_id, channel, recipient, subject, message, delivery_status, sent_at
            """,
            (complaint_id, officer["id"], channel, recipient, subject, body),
        )
        created.append(dict(cur.fetchone()))
    return created
