"""Automated tests for GO 24 AI Services: classifier, metadata verification, routing, and API."""

from __future__ import annotations

import asyncio
import io
import sys
from datetime import datetime, timezone
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.main import app  # noqa: E402
from app.services.classifier import classifier  # noqa: E402
from app.services.evidence_verifier import verify_evidence  # noqa: E402
from app.services.routing import resolve_department_code  # noqa: E402


def _make_jpeg_bytes(width: int = 320, height: int = 240, noisy: bool = True) -> bytes:
    rng = np.random.default_rng(123)
    if noisy:
        arr = rng.integers(30, 220, size=(height, width, 3), dtype=np.uint8)
        # Draw a dark circle in the center to give sharp edges
        cv2.circle(arr, (width // 2, height // 2), 45, (15, 15, 15), -1)
    else:
        arr = np.zeros((height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", arr)
    assert ok
    return buf.tobytes()


def test_classifier_predicts_validation_samples() -> None:
    assert classifier.is_ready(), "Trained model must exist in models/civic_issue_model.joblib"
    sample = next((ROOT / "dataset" / "validation" / "pothole").glob("*.jpg"))
    res = classifier.predict_bytes(sample.read_bytes())
    assert res["detected_category"] in {
        "broken road",
        "garbage dump",
        "open manhole",
        "pothole",
        "road crack",
        "waterlogging",
    }
    assert 0.0 <= res["confidence"] <= 1.0
    assert len(res["all_predictions"]) == 6


def test_evidence_verification_valid_and_flagged() -> None:
    good_bytes = _make_jpeg_bytes(320, 240, noisy=True)
    now_iso = datetime.now(timezone.utc).isoformat()
    rep = verify_evidence(
        good_bytes,
        capture_source="LIVE_CAMERA",
        client_lat=12.9716,
        client_lon=77.5946,
        client_captured_at=now_iso,
        is_duplicate_hash=False,
    )
    assert rep["verification_status"] == "VERIFIED"
    assert rep["evidence_score"] >= 65
    assert rep["gps_present"] is True
    assert rep["timestamp_fresh"] is True

    dup_rep = verify_evidence(
        good_bytes,
        capture_source="FILE_UPLOAD",
        client_lat=12.9716,
        client_lon=77.5946,
        client_captured_at=now_iso,
        is_duplicate_hash=True,
    )
    assert dup_rep["duplicate_detected"] is True
    assert dup_rep["verification_status"] in ("PARTIAL_WARNING", "FAILED")

    black_bytes = _make_jpeg_bytes(320, 240, noisy=False)
    black_rep = verify_evidence(black_bytes, capture_source="FILE_UPLOAD")
    assert black_rep["verification_status"] == "FAILED"


def test_routing_mapping() -> None:
    assert resolve_department_code("pothole") == "ROADS"
    assert resolve_department_code("broken road") == "ROADS"
    assert resolve_department_code("road crack") == "ROADS"
    assert resolve_department_code("garbage dump") == "SANITATION"
    assert resolve_department_code("open manhole") == "DRAINAGE"
    assert resolve_department_code("waterlogging") == "DRAINAGE"


def test_api_analyze_frame_and_verify() -> None:
    sample = next((ROOT / "dataset" / "validation" / "garbage dump").glob("*.jpg"))
    sample_bytes = sample.read_bytes()

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            home_res = await client.get("/")
            assert home_res.status_code == 200
            assert "GO 24 AI Services" in home_res.text

            res = await client.post(
                "/api/ai/analyze-frame",
                files={"file": ("sample.jpg", sample_bytes, "image/jpeg")},
                data={"zone": "Central Zone"},
            )
            assert res.status_code == 200
            body = res.json()
            assert "detected_category" in body
            assert "department" in body

            ver_res = await client.post(
                "/api/evidence/verify",
                files={"file": ("sample.jpg", sample_bytes, "image/jpeg")},
                data={
                    "capture_source": "LIVE_CAMERA",
                    "latitude": "12.9716",
                    "longitude": "77.5946",
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            assert ver_res.status_code == 200
            assert ver_res.json()["gps_present"] is True

    asyncio.run(_run())


def test_end_to_end_postgresql_flow() -> None:
    """Runs full PostgreSQL + Citizen & Authority auth flow when DB is reachable."""

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            health = (await client.get("/api/health")).json()
            if not health["database"]["connected"]:
                print("Skipping live PostgreSQL E2E test (DB not connected in current env):", health["database"]["detail"])
                return

            # 1. Unauthenticated complaint submission should be rejected (401)
            unauth_res = await client.post(
                "/api/complaints",
                data={"submission_mode": "MANUAL", "issue_category": "pothole", "title": "Unauth test"},
            )
            assert unauth_res.status_code == 401

            # 2. Citizen login (seeded demo account)
            cit_login = await client.post(
                "/api/auth/login",
                json={"email": "citizen@go24.gov.in", "password": "Citizen@123", "role": "CITIZEN"},
            )
            assert cit_login.status_code == 200, cit_login.text
            cit_token = cit_login.json()["token"]
            cit_headers = {"Authorization": f"Bearer {cit_token}"}

            # 3. Authority login (seeded Drainage Officer)
            auth_login = await client.post(
                "/api/auth/login",
                json={"email": "arjun.reddy@go24.gov.in", "password": "Officer@123", "role": "AUTHORITY"},
            )
            assert auth_login.status_code == 200, auth_login.text
            auth_token = auth_login.json()["token"]
            auth_headers = {"Authorization": f"Bearer {auth_token}"}

            # 4. Citizen creates complaint via AI_CAMERA
            sample = next((ROOT / "dataset" / "validation" / "open manhole").glob("*.jpg"))
            img = Image.open(io.BytesIO(sample.read_bytes())).convert("RGB")
            arr = np.array(img)
            arr[0, 0, 0] = np.random.randint(0, 255)
            arr[0, 0, 1] = np.random.randint(0, 255)
            out = io.BytesIO()
            Image.fromarray(arr).save(out, format="JPEG", quality=92)
            unique_bytes = out.getvalue()

            create_res = await client.post(
                "/api/complaints",
                headers=cit_headers,
                files={"file": ("camera_frame.jpg", unique_bytes, "image/jpeg")},
                data={
                    "submission_mode": "AI_CAMERA",
                    "zone": "Central Zone",
                    "latitude": "12.9716",
                    "longitude": "77.5946",
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            assert create_res.status_code == 201, create_res.text
            created = create_res.json()
            tracking_code = created["complaint"]["tracking_code"]
            assert created["department"]["code"] in ("DRAINAGE", "ROADS", "SANITATION")
            assert len(created["notifications"]) >= 1

            # 5. Citizen sees it under My Complaints, but cannot update status (403)
            mine_res = await client.get("/api/complaints?mine=true", headers=cit_headers)
            assert mine_res.status_code == 200
            assert any(c["tracking_code"] == tracking_code for c in mine_res.json()["complaints"])

            forbid_res = await client.patch(
                f"/api/complaints/{tracking_code}/status",
                headers=cit_headers,
                json={"status": "RESOLVED", "remarks": "Should be forbidden"},
            )
            assert forbid_res.status_code == 403

            # 6. Authority can inspect notifications & update status to RESOLVED
            notif_res = await client.get("/api/notifications", headers=auth_headers)
            assert notif_res.status_code == 200

            detail_res = await client.get(f"/api/complaints/{tracking_code}")
            assert detail_res.status_code == 200
            assert len(detail_res.json()["status_history"]) >= 2

            patch_res = await client.patch(
                f"/api/complaints/{tracking_code}/status",
                headers=auth_headers,
                json={"status": "RESOLVED", "remarks": "Issue fixed in authenticated E2E test."},
            )
            assert patch_res.status_code == 200
            assert patch_res.json()["complaint"]["status"] == "RESOLVED"

            # 7. Citizen submits feedback
            fb_res = await client.post(
                f"/api/complaints/{tracking_code}/feedback",
                headers=cit_headers,
                json={"rating": 5, "comment": "Smooth & transparent!", "reopen_requested": False},
            )
            assert fb_res.status_code == 201
            assert fb_res.json()["feedback"]["rating"] == 5

    asyncio.run(_run())


if __name__ == "__main__":
    tests = [
        test_classifier_predicts_validation_samples,
        test_evidence_verification_valid_and_flagged,
        test_routing_mapping,
        test_api_analyze_frame_and_verify,
        test_end_to_end_postgresql_flow,
    ]
    for fn in tests:
        print(f"Running {fn.__name__}...", flush=True)
        fn()
        print(f"  PASSED {fn.__name__}", flush=True)
    print("\nAll tests passed!")

