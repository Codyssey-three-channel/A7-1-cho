"""YOLO26s(ONNX, onnxruntime) 탐지기.

모델
    입력  images  [1, 3, 640, 640] float32, RGB, 0~1, letterbox(패딩 값 114)
    출력  output0 [1, 300, 6] = x1, y1, x2, y2, confidence, class_id
          좌표는 letterbox된 640x640 입력 픽셀 기준. end2end(NMS-free) 모델이라 NMS를 하지 않는다.

`Detector` 계약(app/detector.py)을 따른다.
    - 입력은 BGR uint8 (H, W, 3)
    - 출력 bbox는 원본 이미지 기준 0~1 정규화 좌표
    - 모델 파일이 없거나 로드·추론에 실패하면 DetectorError
    - 신뢰도 필터링은 백엔드(A7_MIN_CONFIDENCE)가 한다. 여기서는 패딩 슬롯 제거용
      하한(`conf_floor`, 기본 0.05)만 적용해 낮은 신뢰도 탐지도 실험 기록으로 남긴다.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import cv2
import numpy as np

from .detector import DetectionResult, DetectorError

REPO_DIR = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_PATH = REPO_DIR / "models" / "model.onnx"
INPUT_SIZE = 640
PAD_VALUE = 114

COCO_CLASSES: tuple[str, ...] = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat",
    "traffic light", "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog",
    "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella",
    "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite",
    "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle",
    "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant",
    "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard", "cell phone",
    "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors",
    "teddy bear", "hair drier", "toothbrush",
)
assert len(COCO_CLASSES) == 80


def model_path() -> Path:
    """A7_MODEL_PATH가 있으면 그 경로, 없으면 레포 루트 models/model.onnx."""
    return Path(os.getenv("A7_MODEL_PATH", str(DEFAULT_MODEL_PATH)))


def letterbox(image: np.ndarray, size: int = INPUT_SIZE) -> tuple[np.ndarray, float, tuple[float, float]]:
    """비율 유지 리사이즈 + 가운데 패딩. (패딩된 이미지, 배율, (pad_x, pad_y)) 반환."""
    h, w = image.shape[:2]
    scale = min(size / h, size / w)
    nw, nh = round(w * scale), round(h * scale)
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR) if (nw, nh) != (w, h) else image
    pad_x, pad_y = (size - nw) / 2, (size - nh) / 2
    top, bottom = round(pad_y - 0.1), round(pad_y + 0.1)
    left, right = round(pad_x - 0.1), round(pad_x + 0.1)
    out = cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT,
                             value=(PAD_VALUE, PAD_VALUE, PAD_VALUE))
    # 반올림 보정으로 정확히 size x size 보장
    out = out[:size, :size]
    return out, scale, (float(left), float(top))


def preprocess(image: np.ndarray, size: int = INPUT_SIZE) -> tuple[np.ndarray, float, tuple[float, float]]:
    """BGR uint8 → [1,3,size,size] float32 RGB 0~1."""
    boxed, scale, pad = letterbox(image, size)
    rgb = cv2.cvtColor(boxed, cv2.COLOR_BGR2RGB)
    tensor = rgb.astype(np.float32).transpose(2, 0, 1)[None] / 255.0
    return np.ascontiguousarray(tensor), scale, pad


def restore_boxes(boxes: np.ndarray, scale: float, pad: tuple[float, float], orig_w: int, orig_h: int) -> np.ndarray:
    """letterbox 입력 픽셀 좌표 [N,4] → 원본 기준 0~1 정규화 좌표 [N,4] (잘라내기 포함)."""
    b = np.asarray(boxes, dtype=np.float64).reshape(-1, 4).copy()
    b[:, [0, 2]] = (b[:, [0, 2]] - pad[0]) / scale / orig_w
    b[:, [1, 3]] = (b[:, [1, 3]] - pad[1]) / scale / orig_h
    return np.clip(b, 0.0, 1.0)


def class_name(class_id: int) -> str:
    return COCO_CLASSES[class_id] if 0 <= class_id < len(COCO_CLASSES) else f"class_{class_id}"


class YoloOnnxDetector:
    """YOLO26s ONNX 탐지기. 생성 시 모델을 로드하며 실패하면 DetectorError."""

    name = "yolo26s-onnx"

    def __init__(self, path: str | Path | None = None, conf_floor: float = 0.05) -> None:
        self.path = Path(path) if path is not None else model_path()
        self.conf_floor = conf_floor
        if not self.path.is_file():
            raise DetectorError(f"model file not found: {self.path.name}")
        try:
            import onnxruntime as ort

            self.session = ort.InferenceSession(str(self.path), providers=["CPUExecutionProvider"])
        except Exception as exc:  # 손상된 파일, onnxruntime 미설치 등
            raise DetectorError(f"model load failed: {type(exc).__name__}: {exc}") from exc
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.input_size = shape[2] if isinstance(shape[2], int) else INPUT_SIZE
        self._lock = threading.Lock()  # 세션 공유 시 동시 호출 보호

    def detect(self, image: np.ndarray) -> list[DetectionResult]:
        if image is None or getattr(image, "ndim", 0) != 3 or image.shape[2] != 3 or image.size == 0:
            raise DetectorError("invalid image: expected BGR (H, W, 3)")
        if image.dtype != np.uint8:
            image = np.clip(image, 0, 255).astype(np.uint8)
        h, w = image.shape[:2]
        tensor, scale, pad = preprocess(image, self.input_size)
        try:
            with self._lock:
                out = self.session.run(None, {self.input_name: tensor})[0]
        except Exception as exc:
            raise DetectorError(f"inference failed: {type(exc).__name__}: {exc}") from exc
        return self.postprocess(out, scale, pad, w, h)

    def postprocess(self, out: np.ndarray, scale: float, pad: tuple[float, float],
                    orig_w: int, orig_h: int) -> list[DetectionResult]:
        rows = np.asarray(out).reshape(-1, 6)
        rows = rows[np.isfinite(rows).all(axis=1) & (rows[:, 4] >= self.conf_floor)]
        if rows.size == 0:
            return []
        boxes = restore_boxes(rows[:, :4], scale, pad, orig_w, orig_h)
        results: list[DetectionResult] = []
        for (x1, y1, x2, y2), conf, cls in zip(boxes, rows[:, 4], rows[:, 5]):
            x1, x2 = sorted((float(x1), float(x2)))
            y1, y2 = sorted((float(y1), float(y2)))
            if x2 - x1 <= 0 or y2 - y1 <= 0:  # 이미지 밖(패딩 영역)으로 잘려 사라진 박스
                continue
            results.append(DetectionResult(class_name(int(round(cls))), float(min(max(conf, 0.0), 1.0)),
                                           (x1, y1, x2, y2)))
        results.sort(key=lambda r: r.confidence, reverse=True)
        return results
