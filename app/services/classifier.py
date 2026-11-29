"""Civic issue AI classifier service (live camera frames & uploaded images)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import cv2
import joblib
import numpy as np

from app.config import settings
from app.services.features import extract_features

ISSUE_SEVERITY_MAP: dict[str, str] = {
    "open manhole": "CRITICAL",
    "waterlogging": "HIGH",
    "broken road": "HIGH",
    "pothole": "HIGH",
    "garbage dump": "MEDIUM",
    "road crack": "MEDIUM",
    "streetlight": "MEDIUM",
    "water_supply": "HIGH",
    "other": "LOW",
}

ISSUE_LABELS: dict[str, str] = {
    "broken road": "Broken Road Surface",
    "garbage dump": "Illegal Garbage Dump",
    "open manhole": "Open / Uncovered Manhole",
    "pothole": "Road Pothole",
    "road crack": "Road Surface Crack",
    "waterlogging": "Severe Waterlogging",
    "streetlight": "Streetlight Fault",
    "water_supply": "Water Pipeline Issue",
    "other": "Other Civic Issue",
}


class CivicIssueClassifier:
    """Thread-safe lazy loader and inference wrapper for the trained civic issue model."""

    def __init__(self, model_path: Path | None = None, metrics_path: Path | None = None) -> None:
        self.model_path = model_path or settings.model_path
        self.metrics_path = metrics_path or settings.metrics_path
        self._lock = threading.Lock()
        self._artifact: dict[str, Any] | None = None
        self._metrics: dict[str, Any] | None = None

    def _ensure_loaded(self) -> dict[str, Any]:
        if self._artifact is not None:
            return self._artifact
        with self._lock:
            if self._artifact is None:
                if not self.model_path.exists():
                    raise FileNotFoundError(
                        f"Trained model not found at {self.model_path}. Run `python scripts/train_model.py` first."
                    )
                self._artifact = joblib.load(self.model_path)
                if self.metrics_path.exists():
                    self._metrics = json.loads(self.metrics_path.read_text(encoding="utf-8"))
        return self._artifact

    def is_ready(self) -> bool:
        return self.model_path.exists()

    def get_model_info(self) -> dict[str, Any]:
        if not self.is_ready():
            return {"ready": False, "model_path": str(self.model_path)}
        art = self._ensure_loaded()
        return {
            "ready": True,
            "model_name": art.get("model_name"),
            "classes": art.get("classes", []),
            "val_accuracy": art.get("val_accuracy"),
            "metrics": self._metrics,
        }

    @staticmethod
    def decode_image_bytes(image_bytes: bytes) -> np.ndarray:
        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Unable to decode image bytes. Provide a valid JPEG/PNG/WebP image.")
        return img

    def predict_bytes(self, image_bytes: bytes) -> dict[str, Any]:
        img = self.decode_image_bytes(image_bytes)
        return self.predict_image(img)

    def predict_image(self, bgr_image: np.ndarray) -> dict[str, Any]:
        art = self._ensure_loaded()
        model = art["model"]
        classes: list[str] = art["classes"]

        feats = extract_features(bgr_image).reshape(1, -1)
        probs = model.predict_proba(feats)[0]
        ranked = sorted(
            [
                {
                    "category": cls,
                    "label": ISSUE_LABELS.get(cls, cls.title()),
                    "probability": round(float(prob), 4),
                }
                for cls, prob in zip(classes, probs)
            ],
            key=lambda x: x["probability"],
            reverse=True,
        )
        top = ranked[0]
        category = top["category"]
        confidence = top["probability"]

        return {
            "detected_category": category,
            "detected_label": top["label"],
            "confidence": confidence,
            "recommended_severity": ISSUE_SEVERITY_MAP.get(category, "MEDIUM"),
            "model_used": art.get("model_name", "civic_issue_ensemble"),
            "all_predictions": ranked,
        }


classifier = CivicIssueClassifier()
