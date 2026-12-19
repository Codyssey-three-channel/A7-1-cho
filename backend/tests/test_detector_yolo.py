"""YOLO ONNX 탐지기 테스트.

모델이 필요 없는 테스트: 모델 없음 오류, letterbox/전처리, 좌표 복원, 후처리, 탐지기 선택.
모델이 필요한 테스트: models/model.onnx(또는 A7_MODEL_PATH)가 없으면 skip.
"""

import os

# API 테스트(test_api.py)는 MockDetector 결과를 전제로 한다. 모델 파일이 있으면 기본값이
# yolo로 바뀌므로, 테스트 세션에서는 명시하지 않은 경우 mock을 쓰게 한다.
# (수집 단계에서 실행되어 test_api의 첫 get_detector() 호출보다 먼저 적용된다.)
os.environ.setdefault("A7_DETECTOR", "mock")

import numpy as np
import pytest

from app import detector as det_mod
from app.detector import DetectionResult, DetectorError, MockDetector
from app.detector_yolo import (
    COCO_CLASSES,
    PAD_VALUE,
    YoloOnnxDetector,
    class_name,
    letterbox,
    model_path,
    preprocess,
    restore_boxes,
)

HAS_MODEL = model_path().is_file()
needs_model = pytest.mark.skipif(not HAS_MODEL, reason="model file not present")


# --- 모델 없음 / 로드 실패 -------------------------------------------------

def test_missing_model_raises_detector_error(tmp_path):
    with pytest.raises(DetectorError, match="not found"):
        YoloOnnxDetector(tmp_path / "nope.onnx")


def test_corrupt_model_raises_detector_error(tmp_path):
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"not an onnx model")
    with pytest.raises(DetectorError, match="load failed"):
        YoloOnnxDetector(bad)


# --- 전처리 ----------------------------------------------------------------

def test_class_mapping():
    assert len(COCO_CLASSES) == 80
    assert class_name(0) == "person"
    assert class_name(28) == "suitcase"
    assert class_name(39) == "bottle"
    assert class_name(56) == "chair"
    assert class_name(79) == "toothbrush"
    assert class_name(80) == "class_80"


@pytest.mark.parametrize("h,w", [(480, 640), (360, 640), (1000, 300), (640, 640), (100, 50)])
def test_letterbox_shape_and_padding(h, w):
    img = np.zeros((h, w, 3), np.uint8)
    out, scale, (px, py) = letterbox(img, 640)
    assert out.shape == (640, 640, 3)
    assert scale == pytest.approx(min(640 / h, 640 / w))
    nw, nh = round(w * scale), round(h * scale)
    # 이미지 영역은 0, 패딩 영역은 114
    assert out[int(py) + nh // 2, int(px) + nw // 2].tolist() == [0, 0, 0]
    if py >= 1:
        assert out[0, 320].tolist() == [PAD_VALUE] * 3
    if px >= 1:
        assert out[320, 0].tolist() == [PAD_VALUE] * 3


def test_preprocess_rgb_order_and_range():
    img = np.zeros((480, 640, 3), np.uint8)
    img[..., 0] = 255  # BGR의 B 채널
    t, scale, pad = preprocess(img)
    assert t.shape == (1, 3, 640, 640) and t.dtype == np.float32
    assert 0.0 <= t.min() and t.max() <= 1.0
    cy = 320
    assert t[0, 2, cy, 320] == pytest.approx(1.0)  # RGB의 B(인덱스 2)
    assert t[0, 0, cy, 320] == pytest.approx(0.0)
    assert t[0, 0, 0, 320] == pytest.approx(PAD_VALUE / 255.0)  # 위쪽 패딩
    assert scale == 1.0 and pad == (0.0, 80.0)


# --- 좌표 복원 / 후처리 ------------------------------------------------------

def test_restore_boxes_roundtrip():
    h, w = 480, 640
    _, scale, (px, py) = letterbox(np.zeros((h, w, 3), np.uint8))
    # 원본 픽셀 (64, 48)-(320, 240) → letterbox 좌표
    lb = np.array([[64 * scale + px, 48 * scale + py, 320 * scale + px, 240 * scale + py]])
    out = restore_boxes(lb, scale, (px, py), w, h)
    assert out[0].tolist() == pytest.approx([0.1, 0.1, 0.5, 0.5])


def test_restore_boxes_tall_image_and_clipping():
    h, w = 1000, 300
    _, scale, (px, py) = letterbox(np.zeros((h, w, 3), np.uint8))
    assert py == 0 and px > 0
    lb = np.array([[px - 10, -5, px + 300 * scale + 10, 640 + 5]])  # 패딩까지 넘친 박스
    out = restore_boxes(lb, scale, (px, py), w, h)
    assert out[0].tolist() == pytest.approx([0.0, 0.0, 1.0, 1.0])


def _bare_detector(conf_floor=0.05):
    d = YoloOnnxDetector.__new__(YoloOnnxDetector)  # 모델 로드 없이 후처리만 검사
    d.conf_floor = conf_floor
    return d


def test_postprocess_filters_and_maps():
    h, w = 480, 640
    _, scale, pad = letterbox(np.zeros((h, w, 3), np.uint8))
    raw = np.zeros((1, 300, 6), np.float32)  # 빈 슬롯은 conf 0
    raw[0, 0] = [64, 48 + 80, 320, 240 + 80, 0.87, 28]   # suitcase
    raw[0, 1] = [0, 80, 640, 560, 0.12, 39]             # bottle 낮은 신뢰도도 기록
    raw[0, 2] = [10, 10, 50, 60, 0.9, 0]                # 위쪽 패딩 안에만 있는 박스 → 제거
    raw[0, 3] = [10, 100, 50, 200, np.nan, 0]           # 비정상 값 → 제거
    res = _bare_detector().postprocess(raw, scale, pad, w, h)
    assert [r.class_name for r in res] == ["suitcase", "bottle"]
    assert res[0].confidence == pytest.approx(0.87)
    assert res[0].bbox == pytest.approx((0.1, 0.1, 0.5, 0.5))
    assert all(isinstance(r, DetectionResult) for r in res)


def test_postprocess_empty():
    _, scale, pad = letterbox(np.zeros((480, 640, 3), np.uint8))
    assert _bare_detector().postprocess(np.zeros((1, 300, 6), np.float32), scale, pad, 640, 480) == []


# --- 탐지기 선택 ------------------------------------------------------------

@pytest.fixture
def fresh_registry(monkeypatch):
    saved = det_mod._instance
    det_mod.set_detector(None)
    yield monkeypatch
    det_mod.set_detector(saved)


def test_select_mock_explicit(fresh_registry):
    fresh_registry.setenv("A7_DETECTOR", "mock")
    assert isinstance(det_mod.get_detector(), MockDetector)


def test_select_auto_without_model_falls_back_to_mock(fresh_registry, tmp_path):
    fresh_registry.setenv("A7_DETECTOR", "auto")
    fresh_registry.setenv("A7_MODEL_PATH", str(tmp_path / "none.onnx"))
    assert isinstance(det_mod.get_detector(), MockDetector)


def test_select_yolo_without_model_raises(fresh_registry, tmp_path):
    fresh_registry.setenv("A7_DETECTOR", "yolo")
    fresh_registry.setenv("A7_MODEL_PATH", str(tmp_path / "none.onnx"))
    with pytest.raises(DetectorError):
        det_mod.get_detector()
    assert det_mod._instance is None  # 실패는 캐시하지 않음


def test_select_unknown_raises(fresh_registry):
    fresh_registry.setenv("A7_DETECTOR", "nope")
    with pytest.raises(DetectorError, match="unknown"):
        det_mod.get_detector()


@needs_model
def test_select_auto_with_model_uses_yolo(fresh_registry):
    fresh_registry.setenv("A7_DETECTOR", "auto")
    assert isinstance(det_mod.get_detector(), YoloOnnxDetector)


# --- 실제 모델 추론 (모델 있을 때만) -----------------------------------------

@pytest.fixture(scope="module")
def yolo():
    if not HAS_MODEL:
        pytest.skip("model file not present")
    return YoloOnnxDetector()


@needs_model
def test_real_inference_contract(yolo):
    rng = np.random.default_rng(0)
    img = rng.integers(0, 256, (360, 500, 3), dtype=np.uint8)
    res = yolo.detect(img)
    assert isinstance(res, list)
    for r in res:  # DetectionResult가 생성 시 범위를 검증한다
        assert r.class_name in COCO_CLASSES


@needs_model
def test_real_inference_blank_image_is_empty_or_low(yolo):
    res = yolo.detect(np.full((360, 640, 3), 125, np.uint8))
    assert all(r.confidence < 0.25 for r in res)


@needs_model
def test_real_inference_rejects_invalid_image(yolo):
    with pytest.raises(DetectorError):
        yolo.detect(np.zeros((10, 10), np.uint8))
