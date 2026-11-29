"""FastAPI backend for GO 24 AI Services Civic Grievance & Automated Complaint Platform."""

from __future__ import annotations

import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import settings
from app.db import close_pool, db_healthcheck, get_cursor, init_schema_and_seed
from app.services.auth import (
    create_session,
    fetch_user_profile,
    get_current_user,
    get_optional_user,
    hash_password,
    require_authority,
    verify_password,
)
from app.services.classifier import ISSUE_LABELS, ISSUE_SEVERITY_MAP, classifier
from app.services.evidence_verifier import verify_evidence
from app.services.notifications import notify_officer
from app.services.routing import identify_department_and_officer, resolve_department_code

STATIC_DIR = Path(__file__).resolve().parent / "static"


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    phone: str = Field(default="", max_length=40)
    password: str = Field(..., min_length=6, max_length=128)
    role: str = Field(default="CITIZEN", pattern="^(CITIZEN|AUTHORITY)$")
    department_code: str = Field(default="ROADS", max_length=32)
    designation: str = Field(default="Department Officer", max_length=120)
    zone: str = Field(default="Central Zone", max_length=64)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)
    role: str | None = Field(default=None, pattern="^(CITIZEN|AUTHORITY)$")


class StatusUpdateRequest(BaseModel):
    status: str = Field(..., pattern="^(REGISTERED|VERIFIED|ASSIGNED|IN_PROGRESS|RESOLVED|REJECTED)$")
    changed_by: str = Field(default="", max_length=120)
    remarks: str = Field(default="", max_length=1000)


class FeedbackRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    comment: str = Field(default="", max_length=1500)
    reopen_requested: bool = False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_schema_and_seed()
    except Exception as exc:
        print(f"[WARN] Database startup initialization skipped/failed: {exc}")
    yield
    close_pool()


app = FastAPI(
    title="GO 24 AI Services — Civic Grievance Platform",
    description="AI-powered live camera issue detection, metadata evidence verification, automated department/officer routing, and transparent citizen tracking backed by PostgreSQL.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/uploads", StaticFiles(directory=str(settings.upload_dir)), name="uploads")


def _generate_tracking_code() -> str:
    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    rand_part = secrets.token_hex(2).upper()
    return f"GO24-{date_part}-{rand_part}"


def _safe_float(val: str | float | None) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except ValueError:
        return None


@app.get("/")
def serve_frontend() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built yet.")
    return FileResponse(index_path)


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    db_ok, db_msg = db_healthcheck()
    model_info = classifier.get_model_info()
    return {
        "status": "ok" if (db_ok and model_info.get("ready")) else "degraded",
        "database": {"connected": db_ok, "detail": db_msg},
        "ai_model": model_info,
    }


@app.post("/api/auth/register", status_code=201)
def register_user(payload: RegisterRequest) -> dict[str, Any]:
    email_norm = payload.email.strip().lower()
    if "@" not in email_norm:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    pw_hash = hash_password(payload.password)
    with get_cursor() as cur:
        cur.execute("SELECT 1 FROM users WHERE LOWER(email) = %s", (email_norm,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="An account with this email already exists.")

        officer_id: int | None = None
        if payload.role == "AUTHORITY":
            cur.execute("SELECT id FROM departments WHERE code = %s", (payload.department_code.strip().upper(),))
            dept = cur.fetchone()
            if not dept:
                raise HTTPException(status_code=400, detail="Invalid department_code selected.")
            cur.execute(
                """
                INSERT INTO officers (department_id, name, designation, email, phone, zone)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    dept["id"],
                    payload.full_name.strip(),
                    payload.designation.strip() or "Department Officer",
                    email_norm,
                    payload.phone.strip(),
                    payload.zone.strip() or "Central Zone",
                ),
            )
            officer_id = cur.fetchone()["id"]

        cur.execute(
            """
            INSERT INTO users (full_name, email, phone, password_hash, role, officer_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (payload.full_name.strip(), email_norm, payload.phone.strip(), pw_hash, payload.role, officer_id),
        )
        user_id = cur.fetchone()["id"]
        token = create_session(cur, user_id)
        profile = fetch_user_profile(cur, user_id)

    return {"token": token, "user": profile}


@app.post("/api/auth/login")
def login_user(payload: LoginRequest) -> dict[str, Any]:
    email_norm = payload.email.strip().lower()
    with get_cursor() as cur:
        cur.execute(
            "SELECT id, password_hash, role, is_active FROM users WHERE LOWER(email) = %s",
            (email_norm,),
        )
        row = cur.fetchone()
        if not row or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        if not row["is_active"]:
            raise HTTPException(status_code=403, detail="Account is disabled.")
        if payload.role and row["role"] != payload.role:
            expected_label = "Authority / Officer" if row["role"] == "AUTHORITY" else "Citizen"
            raise HTTPException(
                status_code=403,
                detail=f"This account belongs to the {expected_label} portal. Please switch login tabs.",
            )
        token = create_session(cur, row["id"])
        profile = fetch_user_profile(cur, row["id"])
    return {"token": token, "user": profile}


@app.post("/api/auth/logout")
def logout_user(request: Request) -> dict[str, bool]:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        with get_cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE token = %s", (token,))
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": current_user}


@app.post("/api/ai/analyze-frame")
async def analyze_frame(
    file: UploadFile = File(...),
    zone: str = Form("Central Zone"),
) -> dict[str, Any]:
    """Analyze a live camera frame or uploaded photo for automatic civic issue detection & routing preview."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty image frame received.")

    try:
        prediction = classifier.predict_bytes(raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    detected_category = prediction["detected_category"]
    dept_preview: dict[str, Any] = {"code": resolve_department_code(detected_category), "name": "Auto-routed Department"}
    officer_preview: dict[str, Any] | None = None

    try:
        with get_cursor() as cur:
            dept_preview, officer_preview = identify_department_and_officer(cur, detected_category, zone)
    except Exception:
        pass

    return {
        **prediction,
        "department": dept_preview,
        "officer": officer_preview,
    }


@app.post("/api/evidence/verify")
async def verify_evidence_endpoint(
    file: UploadFile = File(...),
    capture_source: str = Form("FILE_UPLOAD"),
    latitude: str | None = Form(None),
    longitude: str | None = Form(None),
    captured_at: str | None = Form(None),
) -> dict[str, Any]:
    """Verify uploaded or live-captured image metadata, EXIF, GPS, freshness, and duplicate hash."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty file uploaded.")

    import hashlib

    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    is_dup = False
    try:
        with get_cursor() as cur:
            cur.execute("SELECT 1 FROM complaint_evidence WHERE sha256_hash = %s LIMIT 1", (sha256_hash,))
            is_dup = cur.fetchone() is not None
    except Exception:
        pass

    report = verify_evidence(
        raw_bytes,
        capture_source=capture_source,
        client_lat=_safe_float(latitude),
        client_lon=_safe_float(longitude),
        client_captured_at=captured_at,
        is_duplicate_hash=is_dup,
    )
    return report


@app.post("/api/complaints", status_code=201)
async def create_complaint(
    submission_mode: str = Form(...),
    issue_category: str = Form("auto"),
    title: str = Form(""),
    description: str = Form(""),
    severity: str = Form(""),
    citizen_name: str = Form(""),
    citizen_phone: str = Form(""),
    citizen_email: str = Form(""),
    latitude: str | None = Form(None),
    longitude: str | None = Form(None),
    address: str = Form(""),
    zone: str = Form("Central Zone"),
    capture_source: str = Form("FILE_UPLOAD"),
    captured_at: str | None = Form(None),
    file: UploadFile | None = File(None),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Register a new civic complaint (AI_CAMERA or MANUAL), verify evidence, route & notify officer."""
    resolved_citizen_name = citizen_name.strip() or current_user["full_name"]
    resolved_citizen_phone = citizen_phone.strip() or current_user.get("phone", "")
    resolved_citizen_email = citizen_email.strip() or current_user["email"]
    mode = submission_mode.strip().upper()
    if mode not in ("AI_CAMERA", "MANUAL"):
        raise HTTPException(status_code=400, detail="submission_mode must be 'AI_CAMERA' or 'MANUAL'.")

    raw_bytes: bytes | None = None
    filename_ext = ".jpg"
    media_type = "IMAGE"
    if file is not None and file.filename:
        raw_bytes = await file.read()
        if raw_bytes:
            suffix = Path(file.filename).suffix.lower()
            if suffix in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
                filename_ext = suffix
            elif suffix in (".mp4", ".webm", ".mov"):
                filename_ext = suffix
                media_type = "VIDEO"

    if mode == "AI_CAMERA" and not raw_bytes:
        raise HTTPException(status_code=400, detail="AI_CAMERA mode requires a captured camera frame or image.")

    ai_result: dict[str, Any] | None = None
    if raw_bytes and media_type == "IMAGE" and classifier.is_ready():
        try:
            ai_result = classifier.predict_bytes(raw_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    resolved_category = issue_category.strip().lower()
    if resolved_category in ("", "auto") or mode == "AI_CAMERA":
        if ai_result:
            resolved_category = ai_result["detected_category"]
        elif resolved_category in ("", "auto"):
            raise HTTPException(status_code=400, detail="issue_category is required when no AI-analyzable image is provided.")

    resolved_severity = (
        severity.strip().upper()
        if severity and severity.strip().upper() in ("LOW", "MEDIUM", "HIGH", "CRITICAL")
        else ISSUE_SEVERITY_MAP.get(resolved_category, "MEDIUM")
    )
    resolved_title = title.strip() or f"{ISSUE_LABELS.get(resolved_category, resolved_category.title())} reported in {zone}"

    lat_val = _safe_float(latitude)
    lon_val = _safe_float(longitude)

    with get_cursor() as cur:
        # Generate unique tracking code
        tracking_code = _generate_tracking_code()
        cur.execute("SELECT 1 FROM complaints WHERE tracking_code = %s", (tracking_code,))
        while cur.fetchone():
            tracking_code = _generate_tracking_code()
            cur.execute("SELECT 1 FROM complaints WHERE tracking_code = %s", (tracking_code,))

        evidence_report: dict[str, Any] | None = None
        saved_rel_path = ""
        if raw_bytes and media_type == "IMAGE":
            import hashlib

            sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
            cur.execute("SELECT 1 FROM complaint_evidence WHERE sha256_hash = %s LIMIT 1", (sha256_hash,))
            is_dup = cur.fetchone() is not None
            evidence_report = verify_evidence(
                raw_bytes,
                capture_source=capture_source if mode == "MANUAL" else "LIVE_CAMERA",
                client_lat=lat_val,
                client_lon=lon_val,
                client_captured_at=captured_at,
                is_duplicate_hash=is_dup,
            )
            if lat_val is None and evidence_report["gps_lat"] is not None:
                lat_val = evidence_report["gps_lat"]
            if lon_val is None and evidence_report["gps_lon"] is not None:
                lon_val = evidence_report["gps_lon"]

            saved_name = f"{tracking_code}_{sha256_hash[:8]}{filename_ext}"
            saved_path = settings.upload_dir / saved_name
            saved_path.write_bytes(raw_bytes)
            saved_rel_path = f"/uploads/{saved_name}"

        department, officer = identify_department_and_officer(cur, resolved_category, zone)

        evidence_verified = bool(evidence_report and evidence_report["verification_status"] == "VERIFIED")
        evidence_score = int(evidence_report["evidence_score"]) if evidence_report else 0

        if evidence_report and evidence_report["verification_status"] == "FAILED":
            initial_status = "REGISTERED"
        elif officer:
            initial_status = "ASSIGNED"
        elif evidence_verified:
            initial_status = "VERIFIED"
        else:
            initial_status = "REGISTERED"

        cur.execute(
            """
            INSERT INTO complaints (
                tracking_code, submission_mode, issue_category, title, description,
                severity, status, department_id, assigned_officer_id, citizen_user_id,
                citizen_name, citizen_phone, citizen_email,
                latitude, longitude, address, zone,
                ai_confidence, ai_model_used, evidence_verified, evidence_score
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s
            )
            RETURNING *
            """,
            (
                tracking_code,
                mode,
                resolved_category,
                resolved_title,
                description.strip(),
                resolved_severity,
                initial_status,
                department["id"] if department else None,
                officer["id"] if officer else None,
                current_user["id"],
                resolved_citizen_name,
                resolved_citizen_phone,
                resolved_citizen_email,
                lat_val,
                lon_val,
                address.strip(),
                zone.strip() or "Central Zone",
                ai_result["confidence"] if ai_result else None,
                ai_result["model_used"] if ai_result else None,
                evidence_verified,
                evidence_score,
            ),
        )
        complaint = dict(cur.fetchone())
        complaint_id = complaint["id"]

        if evidence_report:
            cur.execute(
                """
                INSERT INTO complaint_evidence (
                    complaint_id, file_path, media_type, sha256_hash, file_size_bytes,
                    width, height, exif_json, capture_source, captured_at,
                    gps_lat, gps_lon, gps_present, timestamp_fresh,
                    tamper_check_passed, duplicate_detected, blur_score, brightness_score,
                    verification_status, verification_notes
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s::jsonb
                )
                RETURNING *
                """,
                (
                    complaint_id,
                    saved_rel_path,
                    media_type,
                    evidence_report["sha256_hash"],
                    evidence_report["file_size_bytes"],
                    evidence_report["width"],
                    evidence_report["height"],
                    json.dumps(evidence_report["exif_json"]),
                    evidence_report["capture_source"],
                    evidence_report["captured_at"],
                    evidence_report["gps_lat"],
                    evidence_report["gps_lon"],
                    evidence_report["gps_present"],
                    evidence_report["timestamp_fresh"],
                    evidence_report["tamper_check_passed"],
                    evidence_report["duplicate_detected"],
                    evidence_report["blur_score"],
                    evidence_report["brightness_score"],
                    evidence_report["verification_status"],
                    json.dumps(evidence_report["verification_notes"]),
                ),
            )
            evidence_row = dict(cur.fetchone())
        else:
            evidence_row = None

        # Transparent status history trail
        cur.execute(
            """
            INSERT INTO complaint_status_history (complaint_id, from_status, to_status, changed_by, remarks)
            VALUES (%s, NULL, 'REGISTERED', %s, %s)
            """,
            (
                complaint_id,
                resolved_citizen_name,
                f"Complaint submitted via {mode} mode.",
            ),
        )
        if evidence_report:
            cur.execute(
                """
                INSERT INTO complaint_status_history (complaint_id, from_status, to_status, changed_by, remarks)
                VALUES (%s, 'REGISTERED', %s, 'GO 24 AI Verification Engine', %s)
                """,
                (
                    complaint_id,
                    "VERIFIED" if evidence_report["verification_status"] != "FAILED" else "REGISTERED",
                    f"Evidence status: {evidence_report['verification_status']} (score {evidence_score}/100).",
                ),
            )
        if officer and initial_status == "ASSIGNED":
            cur.execute(
                """
                INSERT INTO complaint_status_history (complaint_id, from_status, to_status, changed_by, remarks)
                VALUES (%s, %s, 'ASSIGNED', 'GO 24 AI Auto-Router', %s)
                """,
                (
                    complaint_id,
                    "VERIFIED" if evidence_report else "REGISTERED",
                    f"Auto-routed to {department['name']} and assigned to {officer['name']} ({officer['designation']}).",
                ),
            )

        notifications: list[dict[str, Any]] = []
        if officer and department:
            notifications = notify_officer(
                cur=cur,
                complaint_id=complaint_id,
                tracking_code=tracking_code,
                issue_category=resolved_category,
                severity=resolved_severity,
                zone=zone,
                address=address,
                evidence_status=evidence_report["verification_status"] if evidence_report else "NO_MEDIA_MANUAL",
                department=department,
                officer=officer,
            )

    return {
        "complaint": complaint,
        "ai_detection": ai_result,
        "department": department,
        "officer": officer,
        "evidence": evidence_row,
        "notifications": notifications,
    }


@app.get("/api/complaints")
def list_complaints(
    status: str | None = Query(None),
    department_code: str | None = Query(None),
    submission_mode: str | None = Query(None),
    search: str | None = Query(None),
    mine: bool = Query(False),
    assigned_to_me: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if mine or current_user["role"] == "CITIZEN":
        clauses.append("c.citizen_user_id = %s")
        params.append(current_user["id"])
    elif assigned_to_me and current_user.get("officer_id"):
        clauses.append("c.assigned_officer_id = %s")
        params.append(current_user["officer_id"])
    if status:
        clauses.append("c.status = %s")
        params.append(status.upper())
    if department_code:
        clauses.append("d.code = %s")
        params.append(department_code.upper())
    if submission_mode:
        clauses.append("c.submission_mode = %s")
        params.append(submission_mode.upper())
    if search:
        clauses.append("(c.tracking_code ILIKE %s OR c.title ILIKE %s OR c.issue_category ILIKE %s OR c.zone ILIKE %s)")
        like = f"%{search.strip()}%"
        params.extend([like, like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_cursor() as cur:
        cur.execute(
            f"""
            SELECT c.*,
                   d.code AS department_code, d.name AS department_name, d.sla_hours,
                   o.name AS officer_name, o.designation AS officer_designation, o.phone AS officer_phone,
                   ev.file_path AS evidence_file_path, ev.verification_status AS evidence_status,
                   fb.rating AS feedback_rating
            FROM complaints c
            LEFT JOIN departments d ON d.id = c.department_id
            LEFT JOIN officers o ON o.id = c.assigned_officer_id
            LEFT JOIN LATERAL (
                SELECT file_path, verification_status
                FROM complaint_evidence
                WHERE complaint_id = c.id
                ORDER BY id DESC LIMIT 1
            ) ev ON TRUE
            LEFT JOIN LATERAL (
                SELECT rating
                FROM citizen_feedback
                WHERE complaint_id = c.id
                ORDER BY id DESC LIMIT 1
            ) fb ON TRUE
            {where_sql}
            ORDER BY c.created_at DESC
            LIMIT %s
            """,
            tuple(params),
        )
        rows = [dict(r) for r in cur.fetchall()]
    return {"complaints": rows, "count": len(rows)}


@app.get("/api/complaints/{tracking_code}")
def get_complaint_detail(tracking_code: str) -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT c.*,
                   d.code AS department_code, d.name AS department_name, d.sla_hours,
                   d.contact_email AS department_email, d.helpline AS department_helpline,
                   o.name AS officer_name, o.designation AS officer_designation,
                   o.email AS officer_email, o.phone AS officer_phone, o.zone AS officer_zone
            FROM complaints c
            LEFT JOIN departments d ON d.id = c.department_id
            LEFT JOIN officers o ON o.id = c.assigned_officer_id
            WHERE UPPER(c.tracking_code) = UPPER(%s)
            """,
            (tracking_code.strip(),),
        )
        complaint = cur.fetchone()
        if not complaint:
            raise HTTPException(status_code=404, detail=f"Complaint '{tracking_code}' not found.")

        cid = complaint["id"]
        cur.execute("SELECT * FROM complaint_evidence WHERE complaint_id = %s ORDER BY id ASC", (cid,))
        evidence = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT * FROM complaint_status_history WHERE complaint_id = %s ORDER BY created_at ASC, id ASC", (cid,))
        history = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT * FROM officer_notifications WHERE complaint_id = %s ORDER BY sent_at DESC", (cid,))
        notifications = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT * FROM citizen_feedback WHERE complaint_id = %s ORDER BY created_at DESC", (cid,))
        feedback = [dict(r) for r in cur.fetchall()]

    return {
        "complaint": dict(complaint),
        "evidence": evidence,
        "status_history": history,
        "notifications": notifications,
        "feedback": feedback,
    }


@app.patch("/api/complaints/{tracking_code}/status")
def update_complaint_status(
    tracking_code: str,
    payload: StatusUpdateRequest,
    authority: dict[str, Any] = Depends(require_authority),
) -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute("SELECT id, status FROM complaints WHERE UPPER(tracking_code) = UPPER(%s)", (tracking_code.strip(),))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Complaint '{tracking_code}' not found.")

        cid = row["id"]
        prev_status = row["status"]
        new_status = payload.status

        cur.execute(
            """
            UPDATE complaints
            SET status = %s,
                updated_at = NOW(),
                resolved_at = CASE WHEN %s = 'RESOLVED' THEN NOW() ELSE resolved_at END
            WHERE id = %s
            RETURNING *
            """,
            (new_status, new_status, cid),
        )
        updated = dict(cur.fetchone())

        actor = payload.changed_by.strip() or f"{authority['full_name']} ({authority.get('officer_designation') or 'Authority'})"
        cur.execute(
            """
            INSERT INTO complaint_status_history (complaint_id, from_status, to_status, changed_by, remarks)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                cid,
                prev_status,
                new_status,
                actor,
                payload.remarks.strip() or f"Status updated from {prev_status} to {new_status}.",
            ),
        )

        # Acknowledge any pending officer notifications when officer acts
        cur.execute(
            """
            UPDATE officer_notifications
            SET acknowledged_at = COALESCE(acknowledged_at, NOW())
            WHERE complaint_id = %s
            """,
            (cid,),
        )
    return {"complaint": updated}


@app.post("/api/complaints/{tracking_code}/feedback", status_code=201)
def submit_feedback(
    tracking_code: str,
    payload: FeedbackRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.status, c.department_id, c.assigned_officer_id, c.issue_category, c.severity, c.zone, c.address
            FROM complaints c
            WHERE UPPER(c.tracking_code) = UPPER(%s)
            """,
            (tracking_code.strip(),),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Complaint '{tracking_code}' not found.")

        cid = row["id"]
        cur.execute(
            """
            INSERT INTO citizen_feedback (complaint_id, rating, comment, reopen_requested)
            VALUES (%s, %s, %s, %s)
            RETURNING *
            """,
            (cid, payload.rating, payload.comment.strip(), payload.reopen_requested),
        )
        fb = dict(cur.fetchone())

        if payload.reopen_requested and row["status"] in ("RESOLVED", "REJECTED"):
            cur.execute(
                "UPDATE complaints SET status = 'IN_PROGRESS', updated_at = NOW(), resolved_at = NULL WHERE id = %s",
                (cid,),
            )
            cur.execute(
                """
                INSERT INTO complaint_status_history (complaint_id, from_status, to_status, changed_by, remarks)
                VALUES (%s, %s, 'IN_PROGRESS', 'Citizen Feedback', %s)
                """,
                (cid, row["status"], f"Citizen requested reopen (rating {payload.rating}/5): {payload.comment.strip()}"),
            )

    return {"feedback": fb}


@app.get("/api/departments")
def list_departments() -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT d.*,
                   COUNT(c.id) AS total_complaints,
                   COUNT(c.id) FILTER (WHERE c.status NOT IN ('RESOLVED', 'REJECTED')) AS active_complaints,
                   COUNT(c.id) FILTER (WHERE c.status = 'RESOLVED') AS resolved_complaints
            FROM departments d
            LEFT JOIN complaints c ON c.department_id = d.id
            GROUP BY d.id
            ORDER BY d.id ASC
            """
        )
        departments = [dict(r) for r in cur.fetchall()]
    return {"departments": departments}


@app.get("/api/officers")
def list_officers() -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT o.*, d.code AS department_code, d.name AS department_name,
                   COUNT(c.id) FILTER (WHERE c.status NOT IN ('RESOLVED', 'REJECTED')) AS active_load,
                   COUNT(n.id) AS total_notifications
            FROM officers o
            JOIN departments d ON d.id = o.department_id
            LEFT JOIN complaints c ON c.assigned_officer_id = o.id
            LEFT JOIN officer_notifications n ON n.officer_id = o.id
            GROUP BY o.id, d.code, d.name
            ORDER BY d.id ASC, o.id ASC
            """
        )
        officers = [dict(r) for r in cur.fetchall()]
    return {"officers": officers}


@app.get("/api/notifications")
def list_notifications(
    limit: int = Query(30, ge=1, le=100),
    mine: bool = Query(False),
    authority: dict[str, Any] = Depends(require_authority),
) -> dict[str, Any]:
    where_sql = ""
    params: list[Any] = []
    if mine and authority.get("officer_id"):
        where_sql = "WHERE n.officer_id = %s"
        params.append(authority["officer_id"])
    params.append(limit)
    with get_cursor() as cur:
        cur.execute(
            f"""
            SELECT n.*, o.name AS officer_name, o.designation AS officer_designation,
                   c.tracking_code, c.issue_category, c.severity, c.status AS complaint_status
            FROM officer_notifications n
            JOIN officers o ON o.id = n.officer_id
            JOIN complaints c ON c.id = n.complaint_id
            {where_sql}
            ORDER BY n.sent_at DESC
            LIMIT %s
            """,
            tuple(params),
        )
        notifications = [dict(r) for r in cur.fetchall()]
    return {"notifications": notifications}


@app.get("/api/analytics")
def get_analytics() -> dict[str, Any]:
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS total_complaints,
                COUNT(*) FILTER (WHERE submission_mode = 'AI_CAMERA') AS ai_camera_count,
                COUNT(*) FILTER (WHERE submission_mode = 'MANUAL') AS manual_count,
                COUNT(*) FILTER (WHERE evidence_verified = TRUE) AS verified_evidence_count,
                COUNT(*) FILTER (WHERE status = 'RESOLVED') AS resolved_count,
                COUNT(*) FILTER (WHERE status NOT IN ('RESOLVED', 'REJECTED')) AS open_count
            FROM complaints
            """
        )
        summary = dict(cur.fetchone())

        cur.execute("SELECT ROUND(AVG(rating)::numeric, 2) AS avg_rating, COUNT(*) AS feedback_count FROM citizen_feedback")
        fb = dict(cur.fetchone())
        summary["avg_rating"] = float(fb["avg_rating"]) if fb["avg_rating"] is not None else None
        summary["feedback_count"] = fb["feedback_count"]

        cur.execute(
            """
            SELECT d.code, d.name, COUNT(c.id) AS count
            FROM departments d
            LEFT JOIN complaints c ON c.department_id = d.id
            GROUP BY d.id
            ORDER BY count DESC, d.id ASC
            """
        )
        by_department = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT issue_category, COUNT(*) AS count
            FROM complaints
            GROUP BY issue_category
            ORDER BY count DESC
            """
        )
        by_category = [dict(r) for r in cur.fetchall()]

    return {
        "summary": summary,
        "by_department": by_department,
        "by_category": by_category,
    }
