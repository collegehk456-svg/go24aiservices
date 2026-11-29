"""Train and evaluate the GO 24 civic issue classifier on dataset/train and dataset/validation."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import joblib
import numpy as np
from sklearn.decomposition import PCA
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, VotingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.features import extract_features  # noqa: E402

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_split(split_dir: Path, augment: bool = False) -> tuple[np.ndarray, np.ndarray, list[str]]:
    classes = sorted([d.name for d in split_dir.iterdir() if d.is_dir()])
    X_list: list[np.ndarray] = []
    y_list: list[int] = []
    for idx, cls_name in enumerate(classes):
        cls_dir = split_dir / cls_name
        for file_path in sorted(cls_dir.iterdir()):
            if file_path.suffix.lower() not in IMAGE_EXTS:
                continue
            img = cv2.imread(str(file_path))
            if img is None:
                continue
            X_list.append(extract_features(img))
            y_list.append(idx)
            if augment:
                # Horizontal flip preserves all 6 civic issue classes
                flipped = cv2.flip(img, 1)
                X_list.append(extract_features(flipped))
                y_list.append(idx)
    return np.vstack(X_list), np.array(y_list, dtype=np.int32), classes


def main() -> None:
    dataset_dir = ROOT / "dataset"
    train_dir = dataset_dir / "train"
    val_dir = dataset_dir / "validation"
    models_dir = ROOT / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    print("Extracting training features (with horizontal-flip augmentation)...")
    X_train, y_train, classes = load_split(train_dir, augment=True)
    print(f"Train samples: {len(X_train)}, feature dim: {X_train.shape[1]}, classes: {classes}")

    print("Extracting validation features...")
    X_val, y_val, val_classes = load_split(val_dir, augment=False)
    assert classes == val_classes, f"Class mismatch: {classes} vs {val_classes}"
    print(f"Validation samples: {len(X_val)} (feature extraction took {time.time() - t0:.1f}s)")

    candidates = {
        "rbf_svm_pca": Pipeline([("scaler", StandardScaler()), ("pca", PCA(n_components=128, random_state=42)), ("clf", SVC(C=4.0, kernel="rbf", probability=True, random_state=42))]),
        "logreg": Pipeline([("scaler", StandardScaler()), ("clf", LogisticRegression(C=0.5, max_iter=1000, random_state=42))]),
        "mlp": Pipeline([("scaler", StandardScaler()), ("clf", MLPClassifier(hidden_layer_sizes=(256, 128), alpha=0.08, max_iter=200, early_stopping=True, random_state=42))]),
        "extratrees": ExtraTreesClassifier(n_estimators=300, random_state=42, n_jobs=-1),
        "histgb": HistGradientBoostingClassifier(max_iter=150, learning_rate=0.08, max_leaf_nodes=31, random_state=42),
    }

    results = {}
    fitted = {}
    for name, model in candidates.items():
        mt0 = time.time()
        print(f"Training {name}...", flush=True)
        model.fit(X_train, y_train)
        preds = model.predict(X_val)
        acc = float(accuracy_score(y_val, preds))
        results[name] = acc
        fitted[name] = model
        print(f"  [{name}] val_acc = {acc:.4f} ({time.time() - mt0:.1f}s)", flush=True)

    # Soft-voting ensemble of diverse top learners
    ensemble = VotingClassifier(
        estimators=[
            ("svm", candidates["rbf_svm_pca"]),
            ("mlp", candidates["mlp"]),
            ("et", candidates["extratrees"]),
            ("hgb", candidates["histgb"]),
        ],
        voting="soft",
        weights=[2, 2, 1, 2],
    )
    et0 = time.time()
    print("Training voting_ensemble...", flush=True)
    ensemble.fit(X_train, y_train)
    ens_preds = ensemble.predict(X_val)
    ens_acc = float(accuracy_score(y_val, ens_preds))
    results["voting_ensemble"] = ens_acc
    print(f"  [voting_ensemble] val_acc = {ens_acc:.4f} ({time.time() - et0:.1f}s)")

    best_name = max(results, key=results.get)
    best_model = ensemble if best_name == "voting_ensemble" else fitted[best_name]
    best_preds = ens_preds if best_name == "voting_ensemble" else best_model.predict(X_val)
    best_acc = results[best_name]

    print(f"\nSelected model: {best_name} (validation accuracy: {best_acc:.4f})")
    report = classification_report(y_val, best_preds, target_names=classes, output_dict=True)
    print(classification_report(y_val, best_preds, target_names=classes))
    cm = confusion_matrix(y_val, best_preds).tolist()

    artifact = {
        "model": best_model,
        "classes": classes,
        "model_name": best_name,
        "val_accuracy": best_acc,
        "feature_dim": int(X_train.shape[1]),
    }
    model_path = models_dir / "civic_issue_model.joblib"
    joblib.dump(artifact, model_path, compress=3)

    metrics_path = models_dir / "metrics.json"
    metrics_payload = {
        "selected_model": best_name,
        "validation_accuracy": round(best_acc, 4),
        "candidate_accuracies": {k: round(v, 4) for k, v in results.items()},
        "classes": classes,
        "train_samples": int(len(X_train)),
        "val_samples": int(len(X_val)),
        "classification_report": report,
        "confusion_matrix": cm,
    }
    metrics_path.write_text(json.dumps(metrics_payload, indent=2), encoding="utf-8")
    print(f"Saved model to {model_path} and metrics to {metrics_path}")


if __name__ == "__main__":
    main()
