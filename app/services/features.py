"""Shared OpenCV feature extraction for civic issue classification (train & inference)."""

from __future__ import annotations

import cv2
import numpy as np

# Fixed HOG descriptor for 128x128 grayscale images -> 1764 dims? Wait:
# With winSize=(128,128), blockSize=(32,32), blockStride=(16,16), cellSize=(16,16), nbins=9:
# blocks = ((128-32)/16 + 1)^2 = 7*7 = 49 blocks, each 2x2 cells * 9 = 36 -> 49 * 36 = 1764 dims
# Or blockSize=(32,32), blockStride=(32,32), cellSize=(16,16), nbins=9 -> 4*4*36 = 576 dims (much faster & compact!)
_HOG = cv2.HOGDescriptor(
    _winSize=(128, 128),
    _blockSize=(32, 32),
    _blockStride=(32, 32),
    _cellSize=(16, 16),
    _nbins=9,
)


def _hsv_hist(hsv: np.ndarray, h_bins: int = 12, s_bins: int = 8, v_bins: int = 8) -> np.ndarray:
    h_hist = cv2.calcHist([hsv], [0], None, [h_bins], [0, 180]).flatten()
    s_hist = cv2.calcHist([hsv], [1], None, [s_bins], [0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [v_bins], [0, 256]).flatten()
    vec = np.concatenate([h_hist, s_hist, v_hist]).astype(np.float32)
    total = vec.sum()
    return vec / total if total > 0 else vec


def _grid_stats(arr: np.ndarray, grid: int = 3) -> np.ndarray:
    h, w = arr.shape[:2]
    ch, cw = h // grid, w // grid
    feats = []
    for r in range(grid):
        for c in range(grid):
            patch = arr[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw]
            feats.append(patch.mean(axis=(0, 1)))
            feats.append(patch.std(axis=(0, 1)))
    return np.concatenate(feats).astype(np.float32)


def extract_features(bgr_image: np.ndarray) -> np.ndarray:
    """Extract a fixed-length feature vector from a BGR OpenCV image."""
    if bgr_image is None or bgr_image.size == 0:
        raise ValueError("Empty image passed to extract_features")

    img160 = cv2.resize(bgr_image, (160, 160), interpolation=cv2.INTER_AREA)
    img128 = cv2.resize(bgr_image, (128, 128), interpolation=cv2.INTER_AREA)

    hsv = cv2.cvtColor(img160, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(img160, cv2.COLOR_BGR2LAB).astype(np.float32) / 255.0
    gray160 = cv2.cvtColor(img160, cv2.COLOR_BGR2GRAY)
    gray128 = cv2.cvtColor(img128, cv2.COLOR_BGR2GRAY)

    # 1. Global + 2x2 spatial pyramid HSV histograms (5 * 28 = 140 dims)
    hsv_feats = [_hsv_hist(hsv)]
    half = 80
    for r in range(2):
        for c in range(2):
            hsv_feats.append(_hsv_hist(hsv[r * half : (r + 1) * half, c * half : (c + 1) * half]))

    # 2. Lab 3x3 spatial color moments (9 * 6 = 54 dims) + global Lab moments (6 dims)
    lab_global = np.concatenate([lab.mean(axis=(0, 1)), lab.std(axis=(0, 1))]).astype(np.float32)
    lab_grid = _grid_stats(lab, grid=3)

    # 3. Center vs border luminance & darkness ratio (helps open manhole / pothole)
    center = gray160[40:120, 40:120].astype(np.float32) / 255.0
    border_mask = np.ones((160, 160), dtype=bool)
    border_mask[40:120, 40:120] = False
    border = gray160[border_mask].astype(np.float32) / 255.0
    dark_center_ratio = float(np.mean(center < 0.25))
    dark_global_ratio = float(np.mean((gray160.astype(np.float32) / 255.0) < 0.25))
    center_border_diff = float(border.mean() - center.mean())
    center_std = float(center.std())

    # 4. Edge, gradient, and texture features
    gx = cv2.Sobel(gray160, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray160, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    lap = cv2.Laplacian(gray160, cv2.CV_32F)
    edges = cv2.Canny(gray160, 60, 160)

    edge_grid = []
    step = 160 // 3
    for r in range(3):
        for c in range(3):
            ep = edges[r * step : (r + 1) * step, c * step : (c + 1) * step]
            mp = mag[r * step : (r + 1) * step, c * step : (c + 1) * step]
            edge_grid.extend([float(np.mean(ep > 0)), float(mp.mean() / 255.0), float(mp.std() / 255.0)])

    # Anisotropy / crack linearity vs isotropic clutter
    gx_mean = float(np.mean(np.abs(gx)) / 255.0)
    gy_mean = float(np.mean(np.abs(gy)) / 255.0)
    hv_ratio = gx_mean / (gy_mean + 1e-5)

    # Smoothness / waterlogging reflection proxy (low local std in bottom half + bright/sky variance)
    blur = cv2.GaussianBlur(gray160.astype(np.float32), (9, 9), 0)
    local_texture = np.abs(gray160.astype(np.float32) - blur) / 255.0
    texture_stats = np.array(
        [
            float(np.mean(edges > 0)),
            float(mag.mean() / 255.0),
            float(mag.std() / 255.0),
            float(np.percentile(mag, 90) / 255.0),
            float(lap.var() / 10000.0),
            float(local_texture.mean()),
            float(local_texture.std()),
            float(np.mean(local_texture < 0.03)),
            gx_mean,
            gy_mean,
            hv_ratio,
            dark_center_ratio,
            dark_global_ratio,
            center_border_diff,
            center_std,
        ],
        dtype=np.float32,
    )

    # 5. Hue/Saturation diversity (garbage dump has high colorfulness & hue entropy)
    sat = hsv[:, :, 1].astype(np.float32) / 255.0
    high_sat_ratio = float(np.mean(sat > 0.4))
    colorfulness_stats = np.array([float(sat.mean()), float(sat.std()), high_sat_ratio], dtype=np.float32)

    # 6. HOG descriptor on 128x128 grayscale (576 dims)
    hog_vec = _HOG.compute(gray128).flatten().astype(np.float32)

    return np.concatenate(
        hsv_feats
        + [
            lab_global,
            lab_grid,
            np.array(edge_grid, dtype=np.float32),
            texture_stats,
            colorfulness_stats,
            hog_vec,
        ]
    ).astype(np.float32)
