"""증거 이미지 렌더링: 구역 폴리곤, 탐지 박스, 접지점, 판정 라벨을 그려 저장."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

# BGR
COLORS = {
    "normal": (80, 180, 60),
    "boundary_warning": (0, 200, 255),
    "violation_candidate": (0, 0, 255),
    "violation_confirmed": (0, 0, 180),
    "absence_candidate": (255, 120, 0),
    "below_threshold": (160, 160, 160),
    "unmapped": (200, 200, 200),
}
ZONE_COLORS = {"KEEP_OUT": (0, 0, 220), "KEEP_IN": (220, 140, 0)}


def _px(pt: Sequence[float], w: int, h: int) -> tuple[int, int]:
    return int(round(pt[0] * w)), int(round(pt[1] * h))


def render(
    image: np.ndarray,
    zones: Sequence[dict],
    detections: Sequence[dict],
    header: str | None = None,
) -> np.ndarray:
    """zones: {name, rule, polygon, status}, detections: {class_name, confidence, bbox, ground_point, judgment}."""
    out = image.copy()
    h, w = out.shape[:2]
    overlay = out.copy()
    for z in zones:
        pts = np.array([_px(p, w, h) for p in z["polygon"]], dtype=np.int32)
        color = ZONE_COLORS.get(z["rule"], (200, 200, 200))
        cv2.fillPoly(overlay, [pts], color)
        cv2.polylines(out, [pts], True, color, 2)
        label = f"{z['rule']} {z.get('status', '')}"
        cv2.putText(out, label, tuple(pts[0] + [4, 16]), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)
    out = cv2.addWeighted(overlay, 0.18, out, 0.82, 0)

    for d in detections:
        color = COLORS.get(d["judgment"], (255, 255, 255))
        x1, y1 = _px(d["bbox"][:2], w, h)
        x2, y2 = _px(d["bbox"][2:], w, h)
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)
        gx, gy = _px(d["ground_point"], w, h)
        cv2.circle(out, (gx, gy), 5, color, -1)
        text = f"{d['class_name']} {d['confidence']:.2f}"
        cv2.putText(out, text, (x1, max(12, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    if header:
        cv2.rectangle(out, (0, 0), (w, 20), (0, 0, 0), -1)
        cv2.putText(out, header, (6, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    return out


def save(image: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("failed to encode evidence image")
    path.write_bytes(buf.tobytes())
