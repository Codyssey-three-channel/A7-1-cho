# 시연용 샘플

이미지·영상 파일은 레포에 넣지 않고 스크립트로 만든다. 모두 레포 루트에서 실행한다.

```bash
.venv/bin/python samples/fetch_coco.py                   # COCO 사진 43장 받기 (약 7MB, samples/coco/)
.venv/bin/python samples/make_samples.py                 # 합성 장면 7장 + 깨진 파일 + 12초 영상 (samples/out/coco/)
.venv/bin/python samples/check_samples.py                # 점검 API로 판정 확인 (임시 DB, 개발 DB는 그대로)
.venv/bin/python samples/confidence_sweep.py             # 신뢰도 기준 실험 표 출력
```

네트워크가 막혀 사진을 못 받으면 `make_samples.py --style shapes`로 단색 도형 장면을 만든다(아래 Mock 시연용).

| 파일 | 하는 일 |
|---|---|
| `coco_sources.json` | 쓰는 COCO 사진 목록(URL, 라이선스, 정답 박스)과 오려 쓸 물체 윤곽 |
| `build_coco_list.py` | 위 목록을 COCO 주석 파일에서 다시 고를 때만 사용 |
| `fetch_coco.py` | 목록의 사진 받기 |
| `make_samples.py` | 시드 구역과 같은 좌표에 바닥 테이프를 그린 합성 장면·영상 생성 |
| `check_samples.py` | TestClient로 이미지·동영상 점검 API를 호출하고 기대 판정과 비교 |
| `confidence_sweep.py` | 임계값별 탐지 수·정밀도·재현율 ([docs/study/confidence.md](../docs/study/confidence.md)) |

## 장면과 기대 판정

`--style coco`는 COCO 윤곽 주석으로 캐리어(suitcase)·의자(chair)·병(bottle)을 오려 회색 바닥 위 정해진 접지점에 붙인다. 실제 YOLO26s가 잡는다.

| 파일 | 카메라 | 장면 | 기대 판정 (YOLO) |
|---|---|---|---|
| `A1_normal.jpg` | CAM-A1 | 박스가 자재 구역 안, 통로 비어 있음 | 모두 정상 |
| `A2_walkway_violation.jpg` | CAM-A1 | 고위험 주통로에 박스 | 주통로 위반 후보 + 잠정 알람 |
| `A3_absent.jpg` | CAM-A1 | 자재 구역 박스 없음, 의자는 구역 밖 | 자재 구역 부재 후보 |
| `A4_boundary.jpg` | CAM-A1 | 박스 접지점이 통로 경계선 위 | 주통로 경계 경고 |
| `B1_normal.jpg` | CAM-B1 | 의자가 설비 구역 밖 | 정상 |
| `B2_chair_violation.jpg` | CAM-B1 | 설비 구역 안에 의자 | 위반 후보 (중위험이라 잠정 알람 아님) |
| `B3_bottle_violation.jpg` | CAM-B1 | 설비 구역 안에 병(윤활유 통 대용) | 위반 후보 |
| `broken.jpg` | 아무 카메라 | 이미지가 아닌 파일 | 점검 불가 |
| `A_move.mp4` | CAM-A1 | 박스가 3~7초에 자재 구역에서 주통로로 이동 | 1초 간격 12프레임: 정상 5 → 경계 경고 1 → 위반 후보 2 → 위반 확정 4 |

영상은 연속 3회 관측 확정 규칙을 보여 주려고 만들었다. 박스가 통로에 들어온 6초, 7초는 위반 후보, 8초부터 위반 확정이다. 자재 구역에는 박스 하나가 계속 남아 있어서 정상이다.

`check_samples.py` 마지막 확인 결과(YOLO26s ONNX, coco 장면): 9건 모두 기대대로. 대상 물체 탐지 신뢰도는 이미지 0.80~0.95, 영상 프레임 0.76~0.96.

## Mock 탐지기 시연과 실제 사진 시연

| | Mock 탐지기 (`A7_DETECTOR=mock` 또는 모델 파일 없음) | YOLO26s (`models/model.onnx`) |
|---|---|---|
| 판정 근거 | 이미지 내용과 무관한 고정 탐지 5개 | 실제 이미지 탐지 |
| 쓸 샘플 | 아무 이미지 (`--style shapes`도 가능) | `--style coco` 장면, 영상 |
| CAM-A1 결과 | 항상 주통로 위반. 시드에 오늘 2회 관측이 있어 첫 업로드에서 3회째로 위반 확정 | 장면별로 다름 (위 표) |
| CAM-B1 결과 | 항상 설비 구역 경계 경고 | 장면별로 다름 |

`--style shapes` 도형 장면은 YOLO가 아무것도 잡지 못한다(확인함: CAM-A1은 모두 자재 구역 부재 후보, CAM-B1은 모두 정상). 화면 흐름만 보여 줄 때 Mock과 함께 쓴다.

## 서버에 직접 올리기

시연 때는 화면(구역 설정 → 샘플 점검)에서 올리면 된다. curl로는 다음과 같다. 카메라 id는 시드 기준 CAM-A1=1, CAM-B1=2.

```bash
curl -F camera_id=1 -F image=@samples/out/coco/A2_walkway_violation.jpg http://localhost:8000/api/inspections
curl -F camera_id=1 -F interval_sec=1 -F video=@samples/out/coco/A_move.mp4 http://localhost:8000/api/inspections/video
```

시드 DB에는 이미 열린 이벤트가 있어서, 올리는 순서에 따라 연속 횟수가 이어진다. 예를 들어 시드 직후 `A2`를 바로 올리면 오늘 관측 2회에 이어 3회째가 되어 바로 위반 확정이 된다. 위반 후보·잠정 알람부터 보여 주려면 `A1_normal`을 먼저 올려 연속을 끊는다. 처음 상태로 돌리려면 `cd backend && ../.venv/bin/python -m app.seed --reset`.

## 출처와 라이선스

- 사진: [COCO 2017](https://cocodataset.org) val 세트에서 **CC BY 2.0** 사진만 골랐다. 각 사진의 저작자는 Flickr 원작자이며, 원본 페이지는 `coco_sources.json`의 `flickr_url`에 있다. 사진과 합성 장면은 레포에 넣지 않는다.
- 박스·윤곽 주석: COCO Consortium, CC BY 4.0.
- 합성 장면을 발표 자료 등에 쓸 때는 "COCO 2017 val 사진(CC BY 2.0, Flickr 원작자) 일부를 잘라 합성" 정도로 표기하고, 오려 쓴 원본(`coco_sources.json`의 `cutouts.file`)의 `flickr_url`을 함께 적는다.
