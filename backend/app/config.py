"""백엔드 설정값.

환경변수로 덮어쓸 수 있는 값은 경로, 판정 기준값, 조회 상한이다. 비밀값은 여기서 다루지 않는다.
"""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("A7_DATA_DIR", str(BACKEND_DIR / "data")))
DB_PATH = Path(os.getenv("A7_DB_PATH", str(DATA_DIR / "app.db")))
EVIDENCE_DIR = DATA_DIR / "evidence"
UPLOAD_DIR = DATA_DIR / "uploads"

# 판정 기준 기본값 (미결정 사항: 멘토링 후 조정)
BOUNDARY_MARGIN = float(os.getenv("A7_BOUNDARY_MARGIN", "0.02"))  # 정규화 좌표 기준 거리
CONFIRM_COUNT = int(os.getenv("A7_CONFIRM_COUNT", "3"))  # 연속 관측 확정 횟수
MIN_CONFIDENCE = float(os.getenv("A7_MIN_CONFIDENCE", "0.25"))  # 이 값 미만 탐지는 기록만 하고 판정 제외

# 탐지기 선택(참고값, 실제 선택은 detector._selected_name()이 매 로드 시 환경변수를 읽는다)
#   auto(기본): 모델 파일(A7_MODEL_PATH, 기본 레포 루트 models/model.onnx)이 있으면 yolo, 없으면 mock
#   mock | yolo | register_detector()로 등록한 이름: 강제 지정
# yolo 로드 실패 시 점검 요청은 inspection_unavailable 점검 기록으로 남는다(500 아님).
DETECTOR = os.getenv("A7_DETECTOR", "auto")

# 동영상 점검 상한 (시연용 보호값)
VIDEO_MAX_FRAMES = int(os.getenv("A7_VIDEO_MAX_FRAMES", "300"))

# 자연어 조회(Text-to-SQL) 실행 상한. LLM 연결값(LLM_API_KEY 등)은 text_to_sql.py가 호출 시점에 읽는다.
QUERY_MAX_ROWS = int(os.getenv("A7_QUERY_MAX_ROWS", "200"))  # 초과분은 잘라내고 truncated=true
QUERY_TIMEOUT_MS = int(os.getenv("A7_QUERY_TIMEOUT_MS", "2000"))  # 초과 시 실행 중단

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def ensure_dirs() -> None:
    for d in (DATA_DIR, EVIDENCE_DIR, UPLOAD_DIR, DB_PATH.parent):
        d.mkdir(parents=True, exist_ok=True)
