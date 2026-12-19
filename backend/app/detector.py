"""탐지기 인터페이스.

백엔드는 아래 `Detector` 프로토콜만 사용한다. 실제 YOLO26s(ONNX) 구현은 AI 담당이
같은 프로토콜을 만족하는 클래스로 작성해 `register_detector()`로 등록하거나
`get_detector()`의 분기에 추가하면 된다(회의 합의 후 반영).

계약
----
입력
    image: numpy.ndarray, shape (H, W, 3), dtype uint8, **BGR** 순서 (cv2.imread/imdecode 결과 그대로)
출력
    list[DetectionResult]
        class_name: str     COCO 클래스 이름 (예: "person", "suitcase", "chair", "bottle")
        confidence: float   0~1
        bbox: (x1, y1, x2, y2)  이미지 너비·높이로 나눈 0~1 정규화 좌표, x1<x2, y1<y2
예외
    탐지 자체를 수행할 수 없으면(모델 로드 실패, 추론 오류 등) `DetectorError`를 던진다.
    백엔드는 이를 잡아 해당 점검을 `inspection_unavailable`로 기록한다.
    "탐지 결과 없음"은 예외가 아니라 빈 리스트다.
기타
    - 신뢰도 필터링은 백엔드가 한다(A7_MIN_CONFIDENCE). 탐지기는 낮은 신뢰도도 넘겨도 된다.
      그래야 신뢰도 기준 실험용 기록이 남는다.
    - NMS는 탐지기 쪽에서 처리한다.
    - `name` 속성은 점검 기록(inspections.detector_name)에 남는다.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np


class DetectorError(RuntimeError):
    """탐지 수행 불가. 점검 불가(inspection_unavailable)로 기록된다."""


@dataclass(frozen=True)
class DetectionResult:
    class_name: str
    confidence: float
    bbox: tuple[float, float, float, float]  # x1, y1, x2, y2 (0~1)

    def __post_init__(self) -> None:
        x1, y1, x2, y2 = self.bbox
        if not (0.0 <= x1 <= x2 <= 1.0 and 0.0 <= y1 <= y2 <= 1.0):
            raise ValueError(f"bbox must be normalized x1<=x2, y1<=y2 in [0,1]: {self.bbox}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be in [0,1]: {self.confidence}")


@runtime_checkable
class Detector(Protocol):
    name: str

    def detect(self, image: np.ndarray) -> list[DetectionResult]:
        """BGR 이미지 한 장에서 객체를 탐지한다. 실패 시 DetectorError."""
        ...


class MockDetector:
    """고정 샘플 탐지를 돌려주는 개발·시연용 탐지기.

    시드 구역 기준으로 다음 판정이 나오도록 배치했다.
      - suitcase (0.15~0.30, 하단 0.85): A 주통로(KEEP_OUT, 고위험) 안 → 위반 후보, 잠정 알람
      - suitcase (0.65~0.85, 하단 0.88): A 자재 적치 구역(KEEP_IN) 안 → 정상
      - chair    (0.60~0.75, 하단 0.60): B 설비 구역 경계(y=0.60) 위 → 경계 경고
      - person   : 매핑된 구역 없음 → 기록만
      - bottle 0.12: 신뢰도 기준 미달 → 기록만
    """

    name = "mock"

    SAMPLES: tuple[DetectionResult, ...] = (
        DetectionResult("suitcase", 0.87, (0.15, 0.60, 0.30, 0.85)),
        DetectionResult("suitcase", 0.81, (0.65, 0.62, 0.85, 0.88)),
        DetectionResult("chair", 0.74, (0.60, 0.30, 0.75, 0.60)),
        DetectionResult("person", 0.92, (0.40, 0.15, 0.50, 0.58)),
        DetectionResult("bottle", 0.12, (0.80, 0.10, 0.84, 0.20)),
    )

    def __init__(self, samples: list[DetectionResult] | None = None) -> None:
        self.samples = list(samples) if samples is not None else list(self.SAMPLES)

    def detect(self, image: np.ndarray) -> list[DetectionResult]:
        if image is None or getattr(image, "ndim", 0) != 3:
            raise DetectorError("invalid image")
        return list(self.samples)


def _yolo_factory() -> Detector:
    from .detector_yolo import YoloOnnxDetector  # 순환 import 방지용 지연 import

    return YoloOnnxDetector()


_REGISTRY: dict[str, Callable[[], Detector]] = {"mock": MockDetector, "yolo": _yolo_factory}
_instance: Detector | None = None


def register_detector(name: str, factory: Callable[[], Detector]) -> None:
    """탐지기 구현 등록. A7_DETECTOR=<name> 환경변수로 선택한다."""
    _REGISTRY[name] = factory


def _selected_name() -> str:
    """A7_DETECTOR가 지정되면 그 값(mock|yolo|auto), 없거나 auto면 모델 파일 유무로 yolo/mock."""
    name = os.getenv("A7_DETECTOR", "auto").strip().lower() or "auto"
    if name == "auto":
        from .detector_yolo import model_path

        return "yolo" if model_path().is_file() else "mock"
    return name


def get_detector() -> Detector:
    global _instance
    if _instance is None:
        name = _selected_name()
        factory = _REGISTRY.get(name)
        if factory is None:
            raise DetectorError(f"unknown detector: {name}")
        _instance = factory()  # yolo 로드 실패 시 DetectorError (캐시하지 않으므로 다음 호출에 재시도)
    return _instance


def set_detector(detector: Detector | None) -> None:
    """테스트나 시연에서 탐지기를 직접 교체할 때 사용."""
    global _instance
    _instance = detector
