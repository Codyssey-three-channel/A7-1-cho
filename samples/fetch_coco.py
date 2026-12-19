"""coco_sources.json에 적힌 COCO val2017 사진을 samples/coco/ 로 받는다.

    python samples/fetch_coco.py

- 모두 CC BY 2.0 사진이다. 레포에는 올리지 않는다(samples/coco/는 .gitignore).
- 이미 받은 파일은 건너뛴다. 전체 약 7MB.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEST = HERE / "coco"


def main() -> int:
    photos = json.loads((HERE / "coco_sources.json").read_text())["photos"]
    DEST.mkdir(exist_ok=True)
    failed = 0
    for p in photos:
        path = DEST / p["file"]
        if path.is_file() and path.stat().st_size > 0:
            continue
        try:
            with urllib.request.urlopen(p["coco_url"], timeout=30) as r:
                data = r.read()
            if not data.startswith(b"\xff\xd8"):
                raise ValueError("not a JPEG")
            path.write_bytes(data)
            print("ok  ", p["file"])
        except Exception as exc:  # 네트워크 차단 등: 받은 것만으로 진행
            failed += 1
            print("fail", p["file"], type(exc).__name__, exc)
    have = sum(1 for p in photos if (DEST / p["file"]).is_file())
    print(f"{have}/{len(photos)} photos in {DEST.relative_to(HERE.parent)}")
    return 1 if failed and not have else 0


if __name__ == "__main__":
    sys.exit(main())
