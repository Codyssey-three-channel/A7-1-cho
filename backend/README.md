# 백엔드 (FastAPI + SQLite)

## 실행

레포 루트의 `.venv`를 쓴다.

```bash
cd backend
../.venv/bin/pip install -r requirements.txt   # 처음 한 번
../.venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

- 처음 띄우면 `backend/data/app.db`를 만들고 시드 데이터(섹터 2, 카메라 3, 구역 3, 지난 7일 점검·이벤트·조치)를 넣는다.
- 시드 다시 넣기: `../.venv/bin/python -m app.seed --reset`
- API 문서: http://localhost:8000/docs
- CORS: `http://localhost:5173` 허용 (프론트 개발 서버)

## 테스트

```bash
# 레포 루트에서
.venv/bin/python -m pytest backend/tests
```

`test_judgment.py`는 판정 순수 함수, `test_api.py`는 임시 DB로 API 전체 흐름, `test_text_to_sql.py`는 조회 안전장치·모의 변환·LLM 어댑터(네트워크 호출 없이 대체)를 확인한다.

## 구조

| 파일 | 역할 |
|---|---|
| `app/judgment.py` | 접지점, 폴리곤 포함, 경계 마진, KEEP_IN/KEEP_OUT/부재 분류, 연속 3회 확정 (순수 함수) |
| `app/detector.py` | `Detector` 프로토콜, `MockDetector`, 탐지기 선택(`get_detector`, auto/mock/yolo) |
| `app/services.py` | 점검 파이프라인(탐지 → 판정 → 이벤트), 담당자 조치 상태 전이 |
| `app/evidence.py` | 증거 이미지(구역·박스·접지점) 렌더링 |
| `app/text_to_sql.py` | 자연어 → SQL(LLM 어댑터 / 규칙 기반 모의 변환), SQL 정적 검사, 읽기 전용 실행 |
| `app/routers/` | API (setup, inspections, events, dashboard/reports, query) |
| `app/seed.py` | 시드 데이터 |

## API 요약

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | DB·탐지기 상태, 판정 기준값 |
| GET/POST | `/api/sectors`, `/api/cameras`, `/api/zones`, `/api/objects` | 설정 목록·생성 (zones, objects는 DELETE도 있음) |
| POST | `/api/inspections` | multipart: `camera_id`, `image`, `captured_at`(선택) |
| POST | `/api/inspections/video` | multipart: `camera_id`, `video`, `interval_sec`(기본 1), `start_time`, `max_frames` |
| GET | `/api/inspections` | 점검 이력 (`sector_id`, `camera_id`, `status`) |
| GET | `/api/events` | 알람 목록. `status=needs_check,confirmed` 처럼 쉼표로 여러 개 |
| POST | `/api/events/{id}/actions` | JSON: `action_type`, `reason`, `actor`, `valid_minutes` |
| GET | `/api/dashboard` | 섹터별 상태, 미확인 건수, 카메라 점검 상태 |
| GET | `/api/reports?period=daily\|weekly\|monthly` | 건수, 조치율, 반복 위반, 추이 |
| GET | `/api/evidence/{file}` | 증거 이미지 |
| POST | `/api/query` | JSON: `question`. 생성 SQL(`sql`), `columns`, `rows`, `truncated`, `mode`(llm/mock) |
| GET | `/api/query/info`, `/api/query/logs` | 조회 모드·상한·허용 테이블·예시 질문 / 최근 실행 기록 |

시각은 UTC이며 응답에 `Z`가 붙는다.

## 자연어 조회 (Text-to-SQL)

| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `LLM_API_KEY` | 없음 | 있으면 LLM 모드, 없으면 규칙 기반 모의 변환. 레포에 올리지 않는다 |
| `LLM_MODEL` | `gpt-4o-mini` | 모델 이름 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI 호환 서버 주소. `/chat/completions`를 붙여 호출(urllib) |
| `LLM_TIMEOUT_SEC` | `30` | LLM 응답 대기 |
| `LLM_TEMPERATURE` | `0` | `none`이면 요청에서 뺀다 |
| `A7_QUERY_MAX_ROWS` | `200` | 결과 행 상한(초과분 절단, `truncated=true`) |
| `A7_QUERY_TIMEOUT_MS` | `2000` | 실행 시간 상한(progress handler로 중단) |

처리 순서: SQL 생성 → `validate_sql`(SELECT/WITH 한 문장, 주석·다중문·쓰기 키워드 거부, FROM/JOIN 허용 테이블 확인)
→ `execute_readonly`(읽기 전용 연결 + authorizer로 SELECT·허용 테이블 읽기만 허용, 시간·행 상한) → `query_logs` 기록.
허용 테이블은 sectors, cameras, zones, objects, inspections, detections, events, actions이며 `query_logs`는 조회 대상이 아니다.

오류 응답의 `detail`은 `{kind, message, sql}`: 400 `rejected`/`sql_error`, 408 `timeout`, 422 `unsupported`(모의 변환 미지원 질문), 502 `llm_error`.
모의 변환에서 "위반"은 `judgment IN (violation_candidate, violation_confirmed)`이고 오탐(`false_positive`)은 뺀다. "지난주"는 최근 7일로 본다.

## 판정과 상태

- 접지점 = 박스 하단 중심. 구역 경계까지 거리가 `A7_BOUNDARY_MARGIN`(기본 0.02) 이하이면 `boundary_warning`.
- KEEP_OUT: 대상이 구역 안 → `violation_candidate`. KEEP_IN: 대상이 모두 구역 밖 → `violation_candidate`, 대상이 안 보임 → `absence_candidate`.
- 같은 구역·객체 후보가 연속 `A7_CONFIRM_COUNT`(기본 3)회 → `violation_confirmed`, 이벤트 상태 `confirmed`. 부재 후보는 판정명은 유지하고 이벤트 상태만 `confirmed`.
- 고위험(high) 구역 위반 후보는 `provisional=true`(잠정 알람). 확정되거나 담당자가 처리하면 해제.
- 신뢰도 `A7_MIN_CONFIDENCE`(기본 0.25) 미만 탐지는 `below_threshold`로 기록만 한다.
- 탐지 실패·이미지 디코드 실패 → 점검 `inspection_unavailable`, 카메라 `unavailable`. 대시보드에서 위반 없음과 구분된다.
  카메라의 마지막 점검이 `max(점검주기×3, A7_STALE_MIN_SEC=3600초)`보다 오래되면 `stale`로 본다.

조치 종류 → 이벤트 상태

| action_type | 의미 | 상태 |
|---|---|---|
| `in_use` | 사용 중 | `in_use` (유효시간 기본 30분, 만료 후 다시 관측되면 `needs_check`) |
| `moving` | 이동 작업 중 | `in_use` |
| `misplaced` | 정위치 이탈 확인 | `confirmed` (판정도 확정) |
| `false_positive` | 오탐 | `false_positive` (종결) |
| `unverifiable` | 확인 불가 | `needs_check` |
| `action_done` | 조치 완료 | `action_done` (종결, 다음 점검 결과로 `follow_up` = improved/recurred) |

종결된 이벤트에 조치를 추가하면 409를 돌려준다.

## 탐지기 선택

| 환경변수 | 값 | 동작 |
|---|---|---|
| `A7_DETECTOR` | `auto`(기본) | 모델 파일이 있으면 YOLO(`yolo`), 없으면 `MockDetector`(`mock`) |
| | `mock` / `yolo` | 강제 지정. 테스트(`tests/conftest.py`)는 `mock`으로 고정한다 |
| `A7_MODEL_PATH` | 파일 경로 | YOLO ONNX 모델 경로. 기본은 레포 루트 `models/model.onnx` |

YOLO 모델 로드나 추론에 실패해도 점검 요청은 500이 아니라 정상 응답(201)이며,
해당 점검은 `inspection_unavailable`(error에 사유)로 기록되고 카메라 상태는 `unavailable`이 된다.
로드 실패는 캐시하지 않으므로 모델을 고치면 다음 요청에서 다시 로드를 시도한다.
현재 탐지기 이름과 로드 상태는 `GET /api/health`의 `detector`, `detector_ok`로 확인한다.

### 탐지기 구현 추가 (AI 담당)

`app/detector.py`의 `Detector` 프로토콜을 따르는 클래스를 만들어 `register_detector("<이름>", factory)`로 등록하고
`A7_DETECTOR=<이름>`으로 실행하면 된다. 입력은 BGR `numpy` 이미지, 출력은 `DetectionResult(class_name, confidence, bbox)` 목록이며
bbox는 `(x1, y1, x2, y2)` 0~1 정규화 좌표다. 탐지를 수행할 수 없으면 `DetectorError`를 던진다.
