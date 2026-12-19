"""API 통합 테스트 (임시 DB, MockDetector)."""

import io

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # lifespan → DB 생성 + 시드
        yield c


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 360), (120, 125, 128)).save(buf, format="PNG")
    return buf.getvalue()


def _camera_id(client, name_prefix: str) -> int:
    return next(c["id"] for c in client.get("/api/cameras").json() if c["name"].startswith(name_prefix))


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["detector"] == "mock"


def test_seed_dashboard_and_reports(client):
    d = client.get("/api/dashboard").json()
    assert len(d["sectors"]) == 2
    a = next(s for s in d["sectors"] if s["name"].startswith("A"))
    b = next(s for s in d["sectors"] if s["name"].startswith("B"))
    assert a["status"] == "violation" and a["provisional_count"] >= 1
    assert b["unavailable_camera_count"] == 1  # 후면 카메라 장애가 위반 없음과 구분돼 보임
    assert any(c["inspection_state"] == "unavailable" for c in b["cameras"])

    w = client.get("/api/reports", params={"period": "weekly"}).json()
    assert w["events"]["total"] >= 5
    assert w["action_rate"] is not None
    assert any(r["zone_name"] == "A 주통로" and r["count"] >= 2 for r in w["repeat_violations"])
    assert len(w["trend"]) == 7
    assert client.get("/api/reports", params={"period": "daily"}).status_code == 200
    assert client.get("/api/reports", params={"period": "yearly"}).status_code == 422


def test_image_inspection_confirms_after_three(client):
    cam = _camera_id(client, "CAM-B1")
    statuses = []
    for _ in range(3):
        r = client.post("/api/inspections", data={"camera_id": cam},
                        files={"image": ("s.png", _png(), "image/png")})
        assert r.status_code == 201, r.text
        statuses.append(r.json()["status"])
        assert r.json()["evidence_url"]
    # MockDetector: B 설비 구역 경계의 의자 → 경계 경고
    assert statuses == ["boundary_warning"] * 3

    cam_a = _camera_id(client, "CAM-A1")
    body = None
    for _ in range(3):
        body = client.post("/api/inspections", data={"camera_id": cam_a},
                           files={"image": ("s.png", _png(), "image/png")}).json()
    assert body["status"] == "violation_confirmed"
    ev_id = next(z["event_id"] for z in body["zone_results"] if z["status"] == "violation_confirmed")
    ev = client.get(f"/api/events/{ev_id}").json()
    assert ev["status"] == "confirmed" and ev["provisional"] is False and ev["consecutive_count"] >= 3
    assert client.get(ev["evidence_url"]).status_code == 200


def test_undecodable_image_is_inspection_unavailable(client):
    cam = _camera_id(client, "CAM-B1")
    r = client.post("/api/inspections", data={"camera_id": cam},
                    files={"image": ("x.png", b"not an image", "image/png")})
    assert r.json()["status"] == "inspection_unavailable"


def test_detector_load_failure_is_inspection_unavailable(client, monkeypatch, tmp_path):
    from app import detector as D

    D.set_detector(None)
    monkeypatch.setenv("A7_DETECTOR", "yolo")
    monkeypatch.setenv("A7_MODEL_PATH", str(tmp_path / "missing.onnx"))
    try:
        cam = _camera_id(client, "CAM-B1")
        r = client.post("/api/inspections", data={"camera_id": cam},
                        files={"image": ("f.png", _png(), "image/png")})
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "inspection_unavailable"
        assert body["detector_name"] == "yolo"
        assert "load failed" in body["error"]
    finally:
        D.set_detector(None)  # 이후 테스트는 다시 mock 로드


def test_event_actions_and_filters(client):
    open_events = client.get("/api/events", params={"status": "needs_check,confirmed"}).json()
    assert open_events
    ev = open_events[0]
    r = client.post(f"/api/events/{ev['id']}/actions",
                    json={"action_type": "in_use", "reason": "작업 중", "actor": "tester", "valid_minutes": 15})
    assert r.status_code == 201 and r.json()["status"] == "in_use"
    assert r.json()["actions"][-1]["valid_until"]
    r = client.post(f"/api/events/{ev['id']}/actions", json={"action_type": "action_done", "reason": "정리"})
    assert r.json()["status"] == "action_done"
    r = client.post(f"/api/events/{ev['id']}/actions", json={"action_type": "in_use"})
    assert r.status_code == 409
    assert client.get("/api/events", params={"status": "bogus"}).status_code == 422


def test_setup_create(client):
    s = client.post("/api/sectors", json={"name": "C 출하장"}).json()
    c = client.post("/api/cameras", json={"sector_id": s["id"], "name": "CAM-C1"}).json()
    z = client.post("/api/zones", json={
        "sector_id": s["id"], "camera_id": c["id"], "name": "C 출하 통로",
        "polygon": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]], "rule": "KEEP_OUT", "risk": "high",
    })
    assert z.status_code == 201
    bad = client.post("/api/zones", json={
        "sector_id": s["id"], "camera_id": c["id"], "name": "bad",
        "polygon": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]], "rule": "KEEP_OUT",
    })
    assert bad.status_code == 422
    o = client.post("/api/objects", json={"zone_id": z.json()["id"], "class_name": "suitcase"})
    assert o.status_code == 201


def test_video_inspection(client, tmp_path):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 180))
    for i in range(30):  # 3초
        writer.write(np.full((180, 320, 3), i * 5, dtype=np.uint8))
    writer.release()
    cam = _camera_id(client, "CAM-B1")
    r = client.post("/api/inspections/video", data={"camera_id": cam, "interval_sec": 1.0},
                    files={"video": ("clip.avi", path.read_bytes(), "video/x-msvideo")})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["processed_frames"] == 3
    assert [i["frame_index"] for i in body["inspections"]] == [0, 10, 20]
