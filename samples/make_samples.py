"""시연용 샘플 이미지·동영상 생성.

시드 데이터의 카메라 구역(CAM-A1, CAM-B1)과 같은 좌표에 바닥 테이프를 그린 합성 장면을 만든다.

    python samples/make_samples.py                 # 기본: --style coco (사진 물체 합성, YOLO가 잡음)
    python samples/make_samples.py --style shapes  # 다운로드 없이 단색 도형만 (Mock 탐지기 시연용)

--style coco 는 먼저 `python samples/fetch_coco.py` 로 COCO 사진을 받아 두어야 한다.
COCO 윤곽 주석으로 suitcase/chair/bottle을 오려 바닥 위 정해진 접지점에 붙인다.
없으면 shapes로 바꿔 만든다.

결과 (samples/out/<style>/, .gitignore 대상)
    A1_normal.jpg ... B3_bottle_violation.jpg   장면별 이미지
    broken.jpg                                  깨진 파일 (점검 불가 시연)
    A_move.mp4                                  박스가 자재 구역 → 주통로로 옮겨지는 12초 영상
    scenes.json                                 장면별 물체 위치와 기대 판정 (check_samples.py가 읽음)
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
W, H = 1280, 720
FPS = 10
VIDEO_SEC = 12

# 시드 구역 (backend/app/seed.py 와 같은 값)
ZONES = {
    "A": [
        ("A 주통로", "KEEP_OUT", [[0.05, 0.55], [0.45, 0.55], [0.45, 0.95], [0.05, 0.95]]),
        ("A 자재 적치 구역", "KEEP_IN", [[0.55, 0.50], [0.95, 0.50], [0.95, 0.95], [0.55, 0.95]]),
    ],
    "B": [
        ("B 프레스 설비 구역", "KEEP_OUT", [[0.30, 0.20], [0.70, 0.20], [0.70, 0.60], [0.30, 0.60]]),
    ],
}


@dataclass
class Obj:
    cutout: str  # coco_sources.json의 cutouts.key
    gx: float  # 접지점 x (0~1)
    gy: float  # 접지점 y (0~1)
    h: float  # 화면 높이 대비 물체 높이


# 장면: (카메라, 물체들, 구역별 기대 판정, 설명)
SCENES = {
    "A1_normal": ("A", [Obj("suitcase_teal", 0.75, 0.86, 0.26)],
                  {"A 주통로": "normal", "A 자재 적치 구역": "normal"},
                  "박스가 자재 구역 안, 통로 비어 있음"),
    "A2_walkway_violation": ("A", [Obj("suitcase_teal", 0.75, 0.86, 0.26), Obj("suitcase_blue", 0.25, 0.88, 0.30)],
                             {"A 주통로": "violation_candidate", "A 자재 적치 구역": "normal"},
                             "고위험 주통로에 박스 → 위반 후보 + 잠정 알람"),
    "A3_absent": ("A", [Obj("chair_black", 0.50, 0.42, 0.26)],
                  {"A 주통로": "normal", "A 자재 적치 구역": "absence_candidate"},
                  "자재 구역 박스 없음 → 부재 후보 (의자는 구역 밖)"),
    "A4_boundary": ("A", [Obj("suitcase_teal", 0.75, 0.86, 0.26), Obj("suitcase_blue", 0.45, 0.80, 0.30)],
                    {"A 주통로": "boundary_warning", "A 자재 적치 구역": "normal"},
                    "박스 접지점이 통로 경계선 위 → 경계 경고"),
    "B1_normal": ("B", [Obj("chair_black", 0.50, 0.88, 0.34)],
                  {"B 프레스 설비 구역": "normal"},
                  "의자가 설비 구역 밖"),
    "B2_chair_violation": ("B", [Obj("chair_black", 0.50, 0.50, 0.34)],
                           {"B 프레스 설비 구역": "violation_candidate"},
                           "설비 구역 안에 의자 → 위반 후보(중위험, 잠정 알람 아님)"),
    "B3_bottle_violation": ("B", [Obj("bottle_brown", 0.40, 0.48, 0.24), Obj("chair_black", 0.80, 0.88, 0.34)],
                            {"B 프레스 설비 구역": "violation_candidate"},
                            "설비 구역 안에 윤활유 통(bottle) → 위반 후보"),
}

# 동영상: 박스가 0~3초 자재 구역 → 3~7초 이동 → 7~12초 주통로에 머묾
VIDEO_OBJ = ("suitcase_blue", 0.90, 0.30)
VIDEO_PATH = [(0.0, 0.64), (3.0, 0.64), (7.0, 0.25), (VIDEO_SEC, 0.25)]


def video_x(t: float) -> float:
    for (t0, x0), (t1, x1) in zip(VIDEO_PATH, VIDEO_PATH[1:]):
        if t0 <= t <= t1:
            return x0 + (x1 - x0) * (t - t0) / (t1 - t0) if t1 > t0 else x0
    return VIDEO_PATH[-1][1]


# ---------------------------------------------------------------------------
# 배경
# ---------------------------------------------------------------------------

def _px(p):
    return int(round(p[0] * W)), int(round(p[1] * H))


def floor(cam: str, seed: int = 0) -> np.ndarray:
    """콘크리트 바닥 + 벽 + 바닥 테이프."""
    rng = np.random.default_rng(seed)
    img = np.empty((H, W, 3), np.uint8)
    # 위에서 아래로 살짝 밝아지는 바닥
    shade = np.linspace(118, 150, H, dtype=np.float32)[:, None, None]
    base = np.concatenate([shade * 0.96, shade, shade * 1.02], axis=2)  # BGR, 약간 따뜻한 회색
    noise = cv2.GaussianBlur(rng.normal(0, 9, (H, W, 1)).astype(np.float32), (0, 0), 1.2)[..., None]
    img[:] = np.clip(base + noise, 0, 255).astype(np.uint8)
    # 벽
    wall_h = int(0.12 * H) if cam == "A" else int(0.08 * H)
    img[:wall_h] = (178, 182, 176)
    cv2.line(img, (0, wall_h), (W, wall_h), (90, 90, 90), 3)
    if cam == "B":  # 프레스 설비 (구역 위쪽 벽 앞)
        cv2.rectangle(img, _px((0.36, 0.0)), _px((0.64, 0.17)), (95, 105, 110), -1)
        cv2.rectangle(img, _px((0.36, 0.0)), _px((0.64, 0.17)), (50, 50, 50), 3)
        cv2.putText(img, "PRESS", _px((0.45, 0.11)), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (40, 40, 40), 3)

    for name, rule, poly in ZONES[cam]:
        pts = np.array([_px(p) for p in poly], np.int32)
        if rule == "KEEP_OUT" and cam == "B":
            _hazard_tape(img, pts)
        else:
            color = (0, 210, 255) if rule == "KEEP_OUT" else (235, 235, 235)  # 통로 노랑, 적치 흰색
            cv2.polylines(img, [pts], True, color, 10, cv2.LINE_AA)
    return img


def _hazard_tape(img: np.ndarray, pts: np.ndarray) -> None:
    """노랑-검정 사선 테이프 (위험 구역 표시)."""
    mask = np.zeros(img.shape[:2], np.uint8)
    cv2.polylines(mask, [pts], True, 255, 14)
    stripes = np.zeros_like(img)
    stripes[:] = (0, 210, 255)
    yy, xx = np.mgrid[0:H, 0:W]
    stripes[((xx + yy) // 18) % 2 == 0] = (20, 20, 20)
    img[mask > 0] = stripes[mask > 0]


# ---------------------------------------------------------------------------
# 물체
# ---------------------------------------------------------------------------

class Cutouts:
    """COCO 윤곽 주석으로 오린 물체 (BGR, 알파)."""

    def __init__(self, coco_dir: Path) -> None:
        meta = json.loads((HERE / "coco_sources.json").read_text())
        self.items: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.classes: dict[str, str] = {}
        for c in meta["cutouts"]:
            src = cv2.imread(str(coco_dir / c["file"]))
            if src is None:
                raise FileNotFoundError(c["file"])
            poly = np.array(c["polygon"], np.float32).reshape(-1, 2)
            x, y, w, h = cv2.boundingRect(poly.astype(np.int32))
            mask = np.zeros(src.shape[:2], np.uint8)
            cv2.fillPoly(mask, [poly.round().astype(np.int32)], 255)
            self.items[c["key"]] = (src[y:y + h, x:x + w].copy(), mask[y:y + h, x:x + w].copy())
            self.classes[c["key"]] = c["class"]

    def paste(self, img: np.ndarray, o: Obj) -> tuple[float, float, float, float]:
        rgb, mask = self.items[o.cutout]
        s = o.h * H / rgb.shape[0]
        nw, nh = max(1, round(rgb.shape[1] * s)), max(1, round(rgb.shape[0] * s))
        rgb = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)
        alpha = cv2.GaussianBlur(cv2.resize(mask, (nw, nh)), (3, 3), 0).astype(np.float32)[..., None] / 255
        x1, y2 = round(o.gx * W - nw / 2), round(o.gy * H)
        return _blend(img, rgb, alpha, x1, y2 - nh)


SHAPE_COLORS = {"suitcase": (60, 110, 170), "chair": (45, 45, 45), "bottle": (30, 80, 30)}
SHAPE_ASPECT = {"suitcase": 1.3, "chair": 0.6, "bottle": 0.35}


def paste_shape(img: np.ndarray, o: Obj) -> tuple[float, float, float, float]:
    cls = o.cutout.split("_")[0]
    nh = round(o.h * H)
    nw = round(nh * SHAPE_ASPECT[cls])
    x1, y1 = round(o.gx * W - nw / 2), round(o.gy * H) - nh
    cv2.rectangle(img, (x1, y1), (x1 + nw, y1 + nh), SHAPE_COLORS[cls], -1)
    cv2.rectangle(img, (x1, y1), (x1 + nw, y1 + nh), (20, 20, 20), 2)
    return x1 / W, y1 / H, (x1 + nw) / W, (y1 + nh) / H


def _blend(img, rgb, alpha, x1, y1):
    """잘린 부분을 고려해 알파 합성. 정규화 bbox 반환."""
    h, w = rgb.shape[:2]
    # 접지 그림자
    cx, by = x1 + w // 2, y1 + h
    shadow = img.copy()
    cv2.ellipse(shadow, (cx, by - 2), (max(4, int(w * 0.45)), max(3, int(h * 0.05))), 0, 0, 360, (60, 60, 60), -1)
    img[:] = cv2.addWeighted(shadow, 0.45, img, 0.55, 0)
    ix1, iy1, ix2, iy2 = max(0, x1), max(0, y1), min(W, x1 + w), min(H, y1 + h)
    if ix1 >= ix2 or iy1 >= iy2:
        return 0.0, 0.0, 0.0, 0.0
    sub = img[iy1:iy2, ix1:ix2].astype(np.float32)
    r = rgb[iy1 - y1:iy2 - y1, ix1 - x1:ix2 - x1].astype(np.float32)
    a = alpha[iy1 - y1:iy2 - y1, ix1 - x1:ix2 - x1]
    img[iy1:iy2, ix1:ix2] = (r * a + sub * (1 - a)).astype(np.uint8)
    return ix1 / W, iy1 / H, ix2 / W, iy2 / H


# ---------------------------------------------------------------------------

def render(cam: str, objs: list[Obj], paster, seed: int) -> tuple[np.ndarray, list[dict]]:
    img = floor(cam, seed)
    placed = []
    for o in sorted(objs, key=lambda o: o.gy):  # 뒤쪽(위) 물체부터
        bbox = paster(img, o)
        placed.append({"class": o.cutout.split("_")[0], "cutout": o.cutout,
                       "ground_point": [o.gx, o.gy], "bbox": [round(v, 4) for v in bbox]})
    return img, placed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--style", choices=["coco", "shapes"], default="coco")
    ap.add_argument("--out", type=Path, default=None, help="기본 samples/out/<style>")
    ap.add_argument("--coco-dir", type=Path, default=HERE / "coco")
    args = ap.parse_args()

    style = args.style
    paster = paste_shape
    if style == "coco":
        try:
            paster = Cutouts(args.coco_dir).paste
        except (FileNotFoundError, OSError) as exc:
            print(f"COCO 사진이 없어 shapes로 만듭니다 ({exc}). 먼저 python samples/fetch_coco.py")
            style = "shapes"
    out = args.out or HERE / "out" / style
    out.mkdir(parents=True, exist_ok=True)

    manifest = {"style": style, "size": [W, H], "scenes": {}, "video": None}
    for i, (name, (cam, objs, expected, desc)) in enumerate(SCENES.items()):
        img, placed = render(cam, objs, paster, seed=i)
        cv2.imwrite(str(out / f"{name}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        manifest["scenes"][name] = {"camera": cam, "description": desc, "expected": expected, "objects": placed}
        print(f"{name}.jpg  {desc}")

    (out / "broken.jpg").write_bytes(b"\xff\xd8 this is not a real jpeg")
    print("broken.jpg  디코드 실패 → 점검 불가")

    vpath = out / "A_move.mp4"
    writer = cv2.VideoWriter(str(vpath), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not writer.isOpened():
        print("동영상 인코더(mp4v)를 열 수 없어 영상은 건너뜁니다")
    else:
        key, gy, h = VIDEO_OBJ
        keep = Obj("suitcase_teal", 0.84, 0.78, 0.22)  # 자재 구역 안쪽에 남아 있는 박스 (정위치 기준)
        track = []
        for f in range(FPS * VIDEO_SEC):
            t = f / FPS
            x = video_x(t)
            img, placed = render("A", [keep, Obj(key, x, gy, h)], paster, seed=100)
            writer.write(img)
            if f % FPS == 0:
                track.append({"t": t, "ground_x": round(x, 3)})
        writer.release()
        manifest["video"] = {"file": vpath.name, "camera": "A", "fps": FPS, "seconds": VIDEO_SEC, "track": track,
                             "description": "자재 구역 박스 1개는 그대로, 다른 박스 1개가 3~7초에 주통로로 이동"}
        print(f"{vpath.name}  {VIDEO_SEC}초, {vpath.stat().st_size // 1024}KB")

    (out / "scenes.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
