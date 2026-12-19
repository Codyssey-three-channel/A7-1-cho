import os
import sys
import tempfile
from pathlib import Path

# backend/ 를 import 경로에 추가 (레포 루트에서 pytest backend/tests 로 실행해도 동작)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# API 테스트가 실제 개발 DB를 건드리지 않도록 임시 데이터 디렉터리 사용
_tmp = tempfile.mkdtemp(prefix="a7_test_")
os.environ.setdefault("A7_DATA_DIR", _tmp)
os.environ.setdefault("A7_DB_PATH", str(Path(_tmp) / "test.db"))
# 모델 파일 유무와 무관하게 고정 샘플로 판정을 검증하도록 Mock 탐지기 사용
os.environ.setdefault("A7_DETECTOR", "mock")
