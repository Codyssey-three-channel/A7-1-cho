"""신뢰도 하한(A7_MIN_CONFIDENCE) 실험.

YOLO26s ONNX를 한 번만 돌리고(탐지기 하한 0.05), 그 결과를 임계값별로 잘라서
탐지 개수, 정답 대비 맞은 것(TP)·틀린 것(FP)·놓친 것(FN), 정밀도·재현율을 비교한다.

    python samples/fetch_coco.py            # COCO 사진 43장
    python samples/make_samples.py          # 합성 장면 (정답 = 붙여 넣은 위치)
    python samples/confidence_sweep.py      # 표를 마크다운으로 출력

정답 비교
    - 클래스: person, suitcase, chair, bottle (프로젝트 대상 + 사람)
    - 같은 클래스, IoU 0.5 이상이면 맞은 것. F1 = 2TP / (2TP + FP + FN). 신뢰도 높은 탐지부터 정답 하나에 하나씩 짝짓는다.
    - COCO 사진은 식탁 위 작은 병처럼 화면에 아주 작게 찍힌 정답도 많다. 현장 카메라에서
      판정할 만한 크기만 보려고 정답 박스 면적이 이미지의 1% 이상인 것을 따로 집계한다(재현율 1%+).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))

from app.detector_yolo import YoloOnnxDetector  # noqa: E402

CLASSES = ("person", "suitcase", "chair", "bottle")
THRESHOLDS = (0.05, 0.1, 0.15, 0.25, 0.4, 0.5, 0.7)
IOU = 0.5
SMALL = 0.01


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def area(b) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])


def load_sets(coco_dir: Path, scene_dir: Path) -> dict[str, list[tuple[str, object, list[dict]]]]:
    """{세트 이름: [(이름, 이미지, 정답 [{class, bbox}])]}"""
    sets: dict[str, list] = {}
    photos = json.loads((HERE / "coco_sources.json").read_text())["photos"]
    items = []
    for p in photos:
        img = cv2.imread(str(coco_dir / p["file"]))
        if img is not None:
            items.append((p["file"], img, p["gt"]))
    if items:
        sets["coco"] = items

    manifest = scene_dir / "scenes.json"
    if manifest.is_file() and json.loads(manifest.read_text())["style"] == "coco":
        m = json.loads(manifest.read_text())
        items = []
        for name, s in m["scenes"].items():
            img = cv2.imread(str(scene_dir / f"{name}.jpg"))
            items.append((name, img, [{"class": o["class"], "bbox": o["bbox"]} for o in s["objects"]]))
        sets["synthetic"] = items
    return sets


def evaluate(dets_by_img, gts_by_img, thr: float) -> dict:
    tp = fp = fn = fn_big = big = 0
    per_cls = defaultdict(lambda: Counter())
    other = 0
    for key, dets in dets_by_img.items():
        gts = gts_by_img[key]
        kept = [d for d in dets if d.confidence >= thr]
        other += sum(1 for d in kept if d.class_name not in CLASSES)
        kept = [d for d in kept if d.class_name in CLASSES]
        used = set()
        for d in kept:  # 신뢰도 내림차순으로 정렬돼 있음
            best, bi = 0.0, None
            for i, g in enumerate(gts):
                if i in used or g["class"] != d.class_name:
                    continue
                v = iou(d.bbox, g["bbox"])
                if v > best:
                    best, bi = v, i
            if bi is not None and best >= IOU:
                used.add(bi)
                tp += 1
                per_cls[d.class_name]["tp"] += 1
            else:
                fp += 1
                per_cls[d.class_name]["fp"] += 1
        for i, g in enumerate(gts):
            is_big = area(g["bbox"]) >= SMALL
            big += is_big
            if i not in used:
                fn += 1
                fn_big += is_big
                per_cls[g["class"]]["fn"] += 1
    n_gt = tp + fn
    return {
        "thr": thr, "det": tp + fp, "other": other, "tp": tp, "fp": fp, "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / n_gt if n_gt else 0.0,
        "recall_big": (big - fn_big) / big if big else 0.0,
        "f1": 2 * tp / (2 * tp + fp + fn) if tp else 0.0,
        "per_cls": per_cls,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco-dir", type=Path, default=HERE / "coco")
    ap.add_argument("--scene-dir", type=Path, default=HERE / "out" / "coco")
    args = ap.parse_args()

    det = YoloOnnxDetector(conf_floor=min(THRESHOLDS))
    sets = load_sets(args.coco_dir, args.scene_dir)
    if not sets:
        sys.exit("이미지가 없습니다. fetch_coco.py / make_samples.py 먼저 실행")

    for set_name, items in sets.items():
        det.detect(items[0][1])  # 첫 호출 워밍업
        t0 = time.perf_counter()
        dets_by_img = {n: det.detect(img) for n, img, _ in items}
        ms = (time.perf_counter() - t0) / len(items) * 1000
        gts_by_img = {n: [g for g in gt if g["class"] in CLASSES] for n, _, gt in items}
        n_gt = sum(len(v) for v in gts_by_img.values())
        n_big = sum(1 for v in gts_by_img.values() for g in v if area(g["bbox"]) >= SMALL)
        print(f"\n### {set_name}: 이미지 {len(items)}장, 정답 {n_gt}개 (면적 1% 이상 {n_big}개), 추론 평균 {ms:.0f}ms/장\n")
        print("| 임계값 | 탐지(4클래스) | 그 외 클래스 | TP | FP | FN | 정밀도 | 재현율 | F1 | 재현율 1%+ |")
        print("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        rows = [evaluate(dets_by_img, gts_by_img, t) for t in THRESHOLDS]
        for r in rows:
            print(f"| {r['thr']:.2f} | {r['det']} | {r['other']} | {r['tp']} | {r['fp']} | {r['fn']} | "
                  f"{r['precision']:.2f} | {r['recall']:.2f} | {r['f1']:.2f} | {r['recall_big']:.2f} |")

        print("\n클래스별 TP/FP (임계값별)\n")
        print("| 클래스 | " + " | ".join(f"{t:.2f}" for t in THRESHOLDS) + " |")
        print("|---|" + "---:|" * len(THRESHOLDS))
        for c in CLASSES:
            cells = [f"{r['per_cls'][c]['tp']}/{r['per_cls'][c]['fp']}" for r in rows]
            print(f"| {c} | " + " | ".join(cells) + " |")

        # 맞은 탐지와 틀린 탐지의 신뢰도 분포 (하한 0.05 기준 전체)
        r0 = THRESHOLDS[0]
        tps, fps = [], []
        for key, dets in dets_by_img.items():
            gts, used = gts_by_img[key], set()
            for d in (d for d in dets if d.class_name in CLASSES and d.confidence >= r0):
                cand = [(iou(d.bbox, g["bbox"]), i) for i, g in enumerate(gts)
                        if g["class"] == d.class_name and i not in used]
                best = max(cand, default=(0.0, None))
                if best[0] >= IOU:
                    used.add(best[1])
                    tps.append(d.confidence)
                else:
                    fps.append(d.confidence)
        bins = [(0.05, 0.1), (0.1, 0.25), (0.25, 0.4), (0.4, 0.5), (0.5, 0.7), (0.7, 1.01)]
        print("\n신뢰도 구간별 맞은/틀린 탐지 수\n")
        print("| 구간 | 맞음 | 틀림 |")
        print("|---|---:|---:|")
        for lo, hi in bins:
            label = f"{lo:.2f}~{min(hi, 1.0):.2f}"
            print(f"| {label} | {sum(lo <= v < hi for v in tps)} | {sum(lo <= v < hi for v in fps)} |")


if __name__ == "__main__":
    main()
