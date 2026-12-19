"""샘플로 점검 API(이미지·동영상)를 실제로 호출해 판정이 시연 시나리오대로 나오는지 확인한다.

    python samples/check_samples.py                       # 탐지기 자동(모델 있으면 yolo), samples/out/coco
    python samples/check_samples.py --detector mock --style shapes

서버를 띄우지 않고 FastAPI TestClient로 호출한다. 임시 폴더에 새 DB를 만들고 시드를 넣으므로
개발 DB(backend/data/app.db)는 건드리지 않는다. 시드 직후 상태에서 아래 순서로 올린다.

    CAM-A1: A1_normal → A2_walkway_violation → A3_absent → A4_boundary → broken.jpg
    CAM-B1: B1_normal → B2_chair_violation → B3_bottle_violation
    CAM-A1: A_move.mp4 (1초 간격)

기대 판정
    yolo  : scenes.json의 expected (장면을 만들 때 정한 물체 위치 기준)
    mock  : 이미지 내용과 무관하게 고정 탐지라서 CAM-A1은 주통로 위반 확정, CAM-B1은 경계 경고.
            시드에 오늘 주통로 박스가 이미 2회 연속 관측돼 있어, 첫 업로드가 3회째가 되어 바로 확정된다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

A_ORDER = ["A1_normal", "A2_walkway_violation", "A3_absent", "A4_boundary"]
B_ORDER = ["B1_normal", "B2_chair_violation", "B3_bottle_violation"]
MOCK_EXPECTED = {
    "A": {"A 주통로": "violation_confirmed", "A 자재 적치 구역": "normal"},
    "B": {"B 프레스 설비 구역": "boundary_warning"},
}
CAMERA_NAMES = {"A": "CAM-A1 조립 통로", "B": "CAM-B1 프레스 전면"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--detector", choices=["auto", "mock", "yolo"], default="auto")
    ap.add_argument("--style", choices=["coco", "shapes"], default="coco")
    args = ap.parse_args()

    src = HERE / "out" / args.style
    manifest_path = src / "scenes.json"
    if not manifest_path.is_file():
        print(f"{src} 에 샘플이 없습니다. 먼저 python samples/make_samples.py --style {args.style}")
        return 2
    manifest = json.loads(manifest_path.read_text())

    # app을 import하기 전에 환경변수를 정해야 config가 임시 DB를 쓴다
    tmp = tempfile.mkdtemp(prefix="a7_samples_")
    os.environ["A7_DATA_DIR"] = tmp
    os.environ["A7_DB_PATH"] = str(Path(tmp) / "samples.db")
    os.environ["A7_DETECTOR"] = args.detector
    sys.path.insert(0, str(REPO / "backend"))
    from fastapi.testclient import TestClient

    from app import judgment as J
    from app.main import app

    fails = 0
    with TestClient(app) as c:
        health = c.get("/api/health").json()
        det = health.get("detector")
        det_name = det.get("name") if isinstance(det, dict) else det
        mock = "mock" in str(det_name)
        print(f"detector: {det_name}   samples: {src.relative_to(REPO)}\n")
        if mock and manifest["style"] == "coco":
            print("(참고) Mock 탐지기는 이미지 내용을 보지 않으므로 고정 결과가 나옵니다.\n")

        cams = {cm["name"]: cm["id"] for cm in c.get("/api/cameras").json()}
        cam_id = {k: cams[v] for k, v in CAMERA_NAMES.items()}
        zone_name = {z["id"]: z["name"] for z in c.get("/api/zones").json()}

        def upload(cam: str, filename: str) -> dict:
            with open(src / filename, "rb") as f:
                r = c.post("/api/inspections", data={"camera_id": cam_id[cam]},
                           files={"image": (filename, f, "image/jpeg")})
            r.raise_for_status()
            return r.json()

        def per_zone(insp: dict) -> dict[str, str]:
            out: dict[str, list[str]] = {}
            for zr in insp["zone_results"]:
                out.setdefault(zone_name[zr["zone_id"]], []).append(zr["status"])
            return {k: J.worst_status(v) for k, v in out.items()}

        def provisional(insp: dict) -> list[str]:
            names = []
            for zr in insp["zone_results"]:
                if zr["event_id"] and zr["status"] == "violation_candidate":
                    ev = c.get(f"/api/events/{zr['event_id']}").json()
                    if ev["provisional"]:
                        names.append(ev["zone_name"])
            return names

        print("== 이미지 점검 ==")
        for name in A_ORDER + ["broken"] + B_ORDER:
            if name == "broken":
                insp = upload("A", "broken.jpg")
                ok = insp["status"] == "inspection_unavailable"
                fails += not ok
                print(f"[{'OK' if ok else 'NG'}] broken.jpg  → {insp['status']} ({insp['error']})")
                continue
            scene = manifest["scenes"][name]
            insp = upload(scene["camera"], f"{name}.jpg")
            got = per_zone(insp)
            want = MOCK_EXPECTED[scene["camera"]] if mock else scene["expected"]
            ok = got == want
            fails += not ok
            dets = ", ".join(f"{d['class_name']} {d['confidence']:.2f}" for d in insp["detections"]
                             if d["judgment"] != "below_threshold") or "-"
            prov = provisional(insp)
            print(f"[{'OK' if ok else 'NG'}] {name}  insp#{insp['id']} {insp['status']}")
            print(f"      탐지: {dets}")
            print(f"      구역: {got}" + (f"  잠정 알람: {prov}" if prov else ""))
            if not ok:
                print(f"      기대: {want}")

        video = manifest.get("video")
        if video:
            print("\n== 동영상 점검 (CAM-A1, 1초 간격) ==")
            with open(src / video["file"], "rb") as f:
                r = c.post("/api/inspections/video",
                           data={"camera_id": cam_id["A"], "interval_sec": "1"},
                           files={"video": (video["file"], f, "video/mp4")})
            r.raise_for_status()
            v = r.json()
            walk = [per_zone(i).get("A 주통로") for i in v["inspections"]]
            keep = [per_zone(i).get("A 자재 적치 구역") for i in v["inspections"]]
            if mock:
                want_walk = ["violation_confirmed"] * len(walk)  # 이미지 점검에서 이어진 연속 관측
            else:
                # 박스 접지점 이동 경로로 기대 판정을 계산 (A 주통로, KEEP_OUT)
                poly = [[0.05, 0.55], [0.45, 0.55], [0.45, 0.95], [0.05, 0.95]]
                gy = 0.90
                raw = [J.judge_zone("KEEP_OUT", poly, [(p["ground_x"], gy - 0.1, p["ground_x"], gy)]).status
                       for p in video["track"]][: len(walk)]
                want_walk = J.run_sequence(raw)
            ok = walk == want_walk and all(s == "normal" for s in keep)
            fails += not ok
            print(f"[{'OK' if ok else 'NG'}] {v['processed_frames']}프레임 / 총 {v['total_frames']}, "
                  f"status_counts={v['status_counts']}")
            for k, i in enumerate(v["inspections"]):
                x = video["track"][k]["ground_x"] if k < len(video["track"]) else None
                print(f"      t={k:>2}s  x={x}  주통로={walk[k]:<20} 자재구역={keep[k]}")
            if walk != want_walk:
                print(f"      기대 주통로: {want_walk}")

    print(f"\n{'모두 기대대로' if not fails else f'{fails}건 기대와 다름'}  (임시 DB: {tmp})")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
