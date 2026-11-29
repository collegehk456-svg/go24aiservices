"""Evidence and metadata verification service (EXIF, GPS, freshness, duplicate & quality checks)."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np
from PIL import ExifTags, Image

EDITING_SOFTWARE_KEYWORDS = (
    "photoshop",
    "gimp",
    "lightroom",
    "canva",
    "snapseed",
    "picsart",
    "illustrator",
    "paint.net",
    "midjourney",
    "dall-e",
    "stable diffusion",
)


def _rational_to_float(val: Any) -> float:
    try:
        return float(val)
    except Exception:
        if isinstance(val, tuple) and len(val) == 2 and val[1]:
            return float(val[0]) / float(val[1])
        return 0.0


def _dms_to_decimal(dms: Any, ref: str) -> float | None:
    try:
        d = _rational_to_float(dms[0])
        m = _rational_to_float(dms[1])
        s = _rational_to_float(dms[2])
        dec = d + m / 60.0 + s / 3600.0
        if ref in ("S", "W"):
            dec = -dec
        return round(dec, 6)
    except Exception:
        return None


def extract_exif_metadata(image_bytes: bytes) -> dict[str, Any]:
    """Extract safe JSON-serializable EXIF metadata and GPS coordinates if present."""
    metadata: dict[str, Any] = {
        "format": None,
        "width": None,
        "height": None,
        "make": None,
        "model": None,
        "software": None,
        "datetime_original": None,
        "exif_gps_lat": None,
        "exif_gps_lon": None,
        "has_exif": False,
    }
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            metadata["format"] = img.format
            metadata["width"], metadata["height"] = img.size
            exif_raw = img.getexif()
            if not exif_raw:
                return metadata

            metadata["has_exif"] = True
            tag_map = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif_raw.items()}
            metadata["make"] = str(tag_map.get("Make")).strip() if tag_map.get("Make") else None
            metadata["model"] = str(tag_map.get("Model")).strip() if tag_map.get("Model") else None
            metadata["software"] = str(tag_map.get("Software")).strip() if tag_map.get("Software") else None
            dt_orig = tag_map.get("DateTimeOriginal") or tag_map.get("DateTime")
            metadata["datetime_original"] = str(dt_orig).strip() if dt_orig else None

            # GPSInfo IFD (tag 34853)
            gps_ifd = exif_raw.get_ifd(34853) if hasattr(exif_raw, "get_ifd") else tag_map.get("GPSInfo")
            if isinstance(gps_ifd, dict) and gps_ifd:
                gps_named = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_ifd.items()}
                lat_dms = gps_named.get("GPSLatitude")
                lat_ref = gps_named.get("GPSLatitudeRef", "N")
                lon_dms = gps_named.get("GPSLongitude")
                lon_ref = gps_named.get("GPSLongitudeRef", "E")
                if lat_dms and lon_dms:
                    metadata["exif_gps_lat"] = _dms_to_decimal(lat_dms, str(lat_ref))
                    metadata["exif_gps_lon"] = _dms_to_decimal(lon_dms, str(lon_ref))
    except Exception:
        pass
    return metadata


def _parse_timestamp(ts_str: str | None) -> datetime | None:
    if not ts_str:
        return None
    cleaned = ts_str.strip()
    # Try ISO format first (browser live camera)
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    # Try EXIF format YYYY:MM:DD HH:MM:SS
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def verify_evidence(
    image_bytes: bytes,
    capture_source: str = "FILE_UPLOAD",
    client_lat: float | None = None,
    client_lon: float | None = None,
    client_captured_at: str | None = None,
    is_duplicate_hash: bool = False,
) -> dict[str, Any]:
    """Run cryptographic, metadata, freshness, tamper, and visual quality verification."""
    sha256_hash = hashlib.sha256(image_bytes).hexdigest()
    file_size = len(image_bytes)
    exif = extract_exif_metadata(image_bytes)

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return {
            "sha256_hash": sha256_hash,
            "file_size_bytes": file_size,
            "width": None,
            "height": None,
            "exif_json": exif,
            "capture_source": capture_source,
            "captured_at": None,
            "gps_lat": client_lat,
            "gps_lon": client_lon,
            "gps_present": False,
            "timestamp_fresh": False,
            "tamper_check_passed": False,
            "duplicate_detected": is_duplicate_hash,
            "blur_score": 0.0,
            "brightness_score": 0.0,
            "evidence_score": 0,
            "verification_status": "FAILED",
            "verification_notes": ["Corrupt or unreadable media file."],
        }

    height, width = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blur_score = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)
    brightness_score = round(float(gray.mean()), 2)

    notes: list[str] = []
    score = 0

    # 1. Resolution & integrity check (20 pts)
    if width >= 240 and height >= 180:
        score += 20
        notes.append(f"Resolution verified ({width}x{height}px).")
    elif width >= 120 and height >= 120:
        score += 10
        notes.append(f"Low resolution ({width}x{height}px); acceptable for preview.")
    else:
        notes.append(f"Image resolution too small ({width}x{height}px).")

    # 2. Visual clarity & exposure check (20 pts)
    if blur_score >= 35.0:
        score += 12
        notes.append(f"Image sharpness passed (Laplacian variance={blur_score}).")
    else:
        notes.append(f"Image appears blurry (Laplacian variance={blur_score} < 35).")

    if 25.0 <= brightness_score <= 235.0:
        score += 8
        notes.append(f"Exposure/brightness normal ({brightness_score}/255).")
    else:
        notes.append(f"Abnormal exposure/brightness ({brightness_score}/255).")

    # 3. Tamper / editing software check (15 pts)
    software_str = (exif.get("software") or "").lower()
    tamper_flagged = any(kw in software_str for kw in EDITING_SOFTWARE_KEYWORDS)
    tamper_check_passed = not tamper_flagged
    if tamper_check_passed:
        score += 15
        if exif.get("make") or exif.get("model"):
            notes.append(f"No editing software tags detected (Device: {exif.get('make') or ''} {exif.get('model') or ''}).".strip())
        else:
            notes.append("No manipulation/editing software tags detected in metadata.")
    else:
        notes.append(f"Metadata flagged editing/AI tool signature: '{exif.get('software')}'.")

    # 4. Duplicate evidence check via SHA-256 (15 pts)
    if not is_duplicate_hash:
        score += 15
        notes.append(f"Unique evidence hash verified (SHA-256: {sha256_hash[:12]}...).")
    else:
        notes.append(f"Duplicate evidence detected: identical image (SHA-256: {sha256_hash[:12]}...) already exists in system.")

    # 5. GPS Geolocation metadata check (15 pts)
    gps_lat = exif.get("exif_gps_lat") if exif.get("exif_gps_lat") is not None else client_lat
    gps_lon = exif.get("exif_gps_lon") if exif.get("exif_gps_lon") is not None else client_lon
    gps_present = gps_lat is not None and gps_lon is not None
    if gps_present:
        score += 15
        gps_src = "EXIF GPS" if exif.get("exif_gps_lat") is not None else "Live Browser Geolocation"
        notes.append(f"Location metadata verified via {gps_src} ({gps_lat:.5f}, {gps_lon:.5f}).")
    else:
        notes.append("No GPS coordinates embedded in EXIF or browser metadata.")

    # 6. Timestamp freshness & live capture source (15 pts)
    captured_dt = _parse_timestamp(exif.get("datetime_original")) or _parse_timestamp(client_captured_at)
    if captured_dt is None and capture_source == "LIVE_CAMERA":
        captured_dt = datetime.now(timezone.utc)
    now_utc = datetime.now(timezone.utc)
    timestamp_fresh = False
    if captured_dt is not None:
        age_hours = abs((now_utc - captured_dt).total_seconds()) / 3600.0
        if age_hours <= 48.0:
            timestamp_fresh = True
            score += 15 if capture_source == "LIVE_CAMERA" else 12
            notes.append(f"Timestamp freshness verified ({age_hours:.1f}h old, source={capture_source}).")
        else:
            score += 4
            notes.append(f"Evidence timestamp is {age_hours:.1f}h old (>48h freshness window).")
    else:
        notes.append("No capture timestamp found in metadata.")

    score = max(0, min(100, score))

    if is_duplicate_hash or not tamper_check_passed or brightness_score < 10.0 or brightness_score > 250.0:
        status = "FAILED" if (brightness_score < 10.0 or not tamper_check_passed) else "PARTIAL_WARNING"
    elif score >= 65:
        status = "VERIFIED"
    elif score >= 40:
        status = "PARTIAL_WARNING"
    else:
        status = "FAILED"

    return {
        "sha256_hash": sha256_hash,
        "file_size_bytes": file_size,
        "width": width,
        "height": height,
        "exif_json": exif,
        "capture_source": capture_source,
        "captured_at": captured_dt.isoformat() if captured_dt else None,
        "gps_lat": gps_lat,
        "gps_lon": gps_lon,
        "gps_present": gps_present,
        "timestamp_fresh": timestamp_fresh,
        "tamper_check_passed": tamper_check_passed,
        "duplicate_detected": is_duplicate_hash,
        "blur_score": blur_score,
        "brightness_score": brightness_score,
        "evidence_score": score,
        "verification_status": status,
        "verification_notes": notes,
    }
