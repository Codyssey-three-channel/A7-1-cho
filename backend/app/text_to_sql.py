"""자연어 질문 → SQL 생성 → 읽기 전용 실행.

구성
    - SQL 생성: LLM 어댑터(OpenAI 호환 /chat/completions, urllib) 또는 규칙 기반 모의 변환
      LLM_API_KEY가 있으면 llm 모드, 없으면 mock 모드. 키 값은 로그·응답·오류 메시지에 남기지 않는다.
    - 안전장치(두 겹)
      1) 정적 검사 validate_sql: SELECT/WITH로 시작하는 한 문장만, 주석·세미콜론 다중문·쓰기 키워드 거부,
         FROM/JOIN 대상이 허용 테이블(기존 모델 테이블)인지 확인
      2) 실행 시 sqlite 보호: 읽기 전용 연결(mode=ro, query_only), authorizer로 SELECT·허용 테이블 읽기·함수만 허용,
         progress handler로 시간 제한, 행 수 상한 초과분 절단

LLM 환경변수
    LLM_API_KEY       없으면 mock 모드
    LLM_MODEL         기본 gpt-4o-mini
    LLM_BASE_URL      기본 https://api.openai.com/v1  (끝에 /chat/completions를 붙여 호출)
    LLM_TIMEOUT_SEC   기본 30
    LLM_TEMPERATURE   기본 0, "none"이면 요청에서 뺀다(temperature를 받지 않는 모델용)
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config

# 조회 허용 테이블: 기존 도메인 모델 테이블만. query_logs, sqlite_master 등은 제외.
ALLOWED_TABLES = frozenset({
    "sectors", "cameras", "zones", "objects", "inspections", "detections", "events", "actions",
})

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_BASE_URL = "https://api.openai.com/v1"

EXAMPLES = [
    "지난주 A라인 통로 위반 몇 건이야",
    "섹터별 현황 보여줘",
    "최근 알람 목록",
    "미처리 알람 보여줘",
    "오늘 B설비 위반 건수",
    "반복 위반 구역",
    "점검 불가 카메라",
]


class QueryError(Exception):
    """조회 실패. kind: rejected / unsupported / sql_error / timeout / llm_error"""

    def __init__(self, kind: str, message: str, sql: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.sql = sql


@dataclass
class Generated:
    sql: str
    mode: str  # llm / mock
    explanation: str | None = None


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    elapsed_ms: int


# ---------------------------------------------------------------------------
# 1) 정적 검사
# ---------------------------------------------------------------------------

_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|truncate|"
    r"grant|revoke|analyze|begin|commit|rollback|savepoint|release|load_extension)\b",
    re.IGNORECASE,
)
_TABLE_REF = re.compile(r"\b(?:from|join)\s+(?:\"([^\"]+)\"|`([^`]+)`|\[([^\]]+)\]|([A-Za-z_][\w.]*))",
                        re.IGNORECASE)
_CTE_NAME = re.compile(r"(?:\bwith\b|,)\s*(?:recursive\s+)?([A-Za-z_]\w*)\s*(?:\([^()]*\)\s*)?as\s*\(",
                       re.IGNORECASE)


def validate_sql(sql: str) -> str:
    """읽기 전용 단일 SELECT인지 검사하고 끝 세미콜론을 뗀 SQL을 돌려준다. 위반이면 QueryError(rejected)."""
    original = sql
    s = (sql or "").strip()
    s = re.sub(r";\s*$", "", s).strip()  # 끝 세미콜론 하나는 허용
    if not s:
        raise QueryError("rejected", "SQL이 비어 있습니다.", original)

    masked = _STRING_LITERAL.sub("''", s)  # 문자열 값 안의 단어·기호는 검사에서 뺀다
    if "'" in masked.replace("''", ""):
        raise QueryError("rejected", "따옴표가 닫히지 않았습니다.", original)
    if "--" in masked or "/*" in masked or "*/" in masked:
        raise QueryError("rejected", "주석이 포함된 SQL은 실행하지 않습니다.", original)
    if ";" in masked:
        raise QueryError("rejected", "여러 문장(세미콜론)은 실행하지 않습니다.", original)
    first = re.match(r"\s*\(*\s*([A-Za-z]+)", masked)
    if not first or first.group(1).lower() not in ("select", "with"):
        raise QueryError("rejected", "SELECT 조회만 허용합니다.", original)
    bad = _FORBIDDEN.search(masked)
    if bad:
        raise QueryError("rejected", f"허용하지 않는 키워드가 있습니다: {bad.group(1).upper()}", original)

    ctes = {m.group(1).lower() for m in _CTE_NAME.finditer(masked)}
    for m in _TABLE_REF.finditer(masked):
        name = next(g for g in m.groups() if g is not None).lower()
        if name.startswith("main."):
            name = name[5:]
        if name not in ALLOWED_TABLES and name not in ctes:
            raise QueryError("rejected", f"조회할 수 없는 테이블입니다: {name}", original)
    return s


# ---------------------------------------------------------------------------
# 2) 읽기 전용 실행
# ---------------------------------------------------------------------------

def _authorizer(action, arg1, arg2, _db, _source):
    if action in (sqlite3.SQLITE_SELECT, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        return sqlite3.SQLITE_OK if (arg1 or "").lower() in ALLOWED_TABLES else sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if (arg2 or "").lower() == "load_extension" else sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _cell(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<binary {len(bytes(v))} bytes>"
    return v


def execute_readonly(sql: str, *, db_path: Path | None = None, max_rows: int | None = None,
                     timeout_ms: int | None = None) -> QueryResult:
    """검사를 통과한 SQL을 읽기 전용 연결로 실행한다."""
    db_path = Path(db_path or config.DB_PATH).resolve()
    max_rows = config.QUERY_MAX_ROWS if max_rows is None else max_rows
    timeout_ms = config.QUERY_TIMEOUT_MS if timeout_ms is None else timeout_ms

    try:
        conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=2)
    except sqlite3.Error as e:
        raise QueryError("sql_error", f"DB를 열 수 없습니다: {e}", sql) from e
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(_authorizer)
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        try:
            cur = conn.execute(sql)
            fetched = cur.fetchmany(max_rows + 1)
        except (sqlite3.Error, sqlite3.Warning) as e:  # 중단, authorizer 거부, 문법 오류, 다중문 등
            msg = str(e)
            if "interrupted" in msg:
                raise QueryError("timeout", f"조회가 제한 시간({timeout_ms}ms)을 넘어 중단했습니다.", sql) from e
            if "not authorized" in msg or "prohibited" in msg or "readonly" in msg:
                raise QueryError("rejected", f"허용되지 않은 접근입니다: {msg}", sql) from e
            raise QueryError("sql_error", f"SQL 실행 오류: {msg}", sql) from e
        columns = [d[0] for d in cur.description or []]
    finally:
        conn.close()
    truncated = len(fetched) > max_rows
    rows = [[_cell(v) for v in r] for r in fetched[:max_rows]]
    return QueryResult(columns, rows, truncated, int((time.monotonic() - started) * 1000))


# ---------------------------------------------------------------------------
# 3) 스키마 설명 (LLM 프롬프트용)
# ---------------------------------------------------------------------------

_COLUMN_NOTES = """\
코드값
- zones.rule: KEEP_IN(구역 안에 있어야 함) / KEEP_OUT(구역 밖에 있어야 함). zones.risk: low / medium / high
- objects: 구역별 감시 대상. class_name은 탐지 클래스(COCO 이름), display_name은 현장 품목명
- inspections.status / detections.judgment: normal / boundary_warning / violation_candidate /
  violation_confirmed / absence_candidate / inspection_unavailable (detections는 below_threshold / unmapped도 있음)
- cameras.status: ok / unavailable / never
- events = 알람. judgment: violation_candidate / violation_confirmed / absence_candidate
  status: needs_check(미확인) / confirmed(확정, 미처리) / in_use(사용 중) / false_positive(오탐, 종결) / action_done(조치 완료, 종결)
  provisional=1 은 고위험 잠정 알람. follow_up: improved / recurred / NULL
- actions.action_type: in_use / moving / misplaced / false_positive / unverifiable / action_done
규칙
- "위반"은 events.judgment IN ('violation_candidate','violation_confirmed') AND events.status <> 'false_positive' 로 본다.
- 위반·알람 발생 시각은 events.first_seen_at, 점검 시각은 inspections.captured_at.
- 시각은 UTC 문자열('YYYY-MM-DD HH:MM:SS.ffffff')이다. 기간은 datetime('now', '-7 days') 처럼 비교한다.
  "지난주", "이번 주"는 최근 7일, "이번 달"은 최근 30일, "오늘"은 datetime('now','localtime','start of day','utc') 이후로 본다.
- 섹터·구역 이름은 자유 문자열이다. 이름 일부로 찾을 때는 LIKE '%통로%' 처럼 쓴다.
"""


def schema_text() -> str:
    from .database import Base  # 순환 import 방지
    from . import models  # noqa: F401  (테이블 등록)

    lines = []
    for name in sorted(ALLOWED_TABLES):
        t = Base.metadata.tables[name]
        cols = []
        for c in t.columns:
            desc = f"{c.name} {c.type}"
            fks = [f"{fk.column.table.name}.{fk.column.name}" for fk in c.foreign_keys]
            if c.primary_key:
                desc += " PK"
            if fks:
                desc += f" -> {fks[0]}"
            cols.append(desc)
        lines.append(f"{name}({', '.join(cols)})")
    return "\n".join(lines) + "\n\n" + _COLUMN_NOTES


def _data_hint() -> str:
    """현재 등록된 섹터·구역 이름 (질문 속 이름을 실제 값에 맞추는 데 쓴다)."""
    try:
        res = execute_readonly(
            "SELECT s.name, z.name FROM sectors s LEFT JOIN zones z ON z.sector_id = s.id ORDER BY s.id, z.id",
            max_rows=100,
        )
    except QueryError:
        return ""
    by_sector: dict[str, list[str]] = {}
    for sname, zname in res.rows:
        by_sector.setdefault(sname, [])
        if zname:
            by_sector[sname].append(zname)
    return "\n".join(f"- 섹터 '{s}': 구역 {', '.join(repr(z) for z in zs) or '없음'}" for s, zs in by_sector.items())


def build_messages(question: str) -> list[dict]:
    max_rows = config.QUERY_MAX_ROWS
    system = (
        "당신은 SQLite 조회문 작성기다. 사용자의 한국어 질문에 답하는 읽기 전용 SQL을 하나만 작성한다.\n"
        "규칙: SELECT(또는 WITH ... SELECT) 한 문장만, 주석·세미콜론 금지, 아래 테이블만 사용, "
        f"목록 조회에는 LIMIT {max_rows} 이하를 붙인다. 결과 컬럼에는 알아보기 쉬운 별칭을 붙인다.\n"
        "설명 없이 SQL만 출력한다.\n\n"
        f"현재 시각(UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"스키마\n{schema_text()}\n"
    )
    hint = _data_hint()
    if hint:
        system += f"\n현재 등록된 섹터·구역\n{hint}\n"
    return [{"role": "system", "content": system}, {"role": "user", "content": question}]


# ---------------------------------------------------------------------------
# 4) LLM 어댑터 (OpenAI 호환 /chat/completions)
# ---------------------------------------------------------------------------

def llm_settings() -> dict | None:
    key = os.getenv("LLM_API_KEY", "").strip()
    if not key:
        return None
    temp = os.getenv("LLM_TEMPERATURE", "0").strip()
    return {
        "api_key": key,
        "model": os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODEL,
        "base_url": (os.getenv("LLM_BASE_URL", "").strip() or DEFAULT_BASE_URL).rstrip("/"),
        "timeout": float(os.getenv("LLM_TIMEOUT_SEC", "30")),
        "temperature": None if temp.lower() in ("", "none") else float(temp),
    }


def current_mode() -> str:
    return "llm" if llm_settings() else "mock"


def extract_sql(content: str) -> str:
    """모델 응답에서 SQL만 꺼낸다 (```sql 코드 블록 우선)."""
    m = re.search(r"```(?:sql|sqlite)?\s*(.*?)```", content or "", re.DOTALL | re.IGNORECASE)
    sql = (m.group(1) if m else content or "").strip()
    return re.sub(r";\s*$", "", sql).strip()


def _post_json(url: str, body: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (설정된 URL만 호출)
        return json.loads(resp.read().decode("utf-8"))


def llm_generate(question: str, settings: dict) -> Generated:
    url = settings["base_url"] + "/chat/completions"
    body: dict[str, Any] = {"model": settings["model"], "messages": build_messages(question)}
    if settings["temperature"] is not None:
        body["temperature"] = settings["temperature"]
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {settings['api_key']}"}
    try:
        data = _post_json(url, body, headers, settings["timeout"])
        content = data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        hint = " (API 키를 확인하세요)" if e.code in (401, 403) else ""
        raise QueryError("llm_error", f"LLM 호출 실패: HTTP {e.code}{hint}") from None
    except urllib.error.URLError as e:
        raise QueryError("llm_error", f"LLM 서버에 연결할 수 없습니다: {e.reason}") from None
    except TimeoutError:
        raise QueryError("llm_error", "LLM 응답 시간이 초과됐습니다.") from None
    except (KeyError, IndexError, TypeError, ValueError):
        raise QueryError("llm_error", "LLM 응답 형식을 해석할 수 없습니다.") from None
    sql = extract_sql(content)
    if not sql:
        raise QueryError("llm_error", "LLM이 SQL을 만들지 못했습니다.")
    return Generated(sql=sql, mode="llm", explanation=f"LLM({settings['model']})이 생성한 SQL")


# ---------------------------------------------------------------------------
# 5) 규칙 기반 모의 변환 (키 없을 때 시연·테스트용)
# ---------------------------------------------------------------------------

VIOLATION = ("(e.judgment IN ('violation_candidate', 'violation_confirmed') "
             "AND e.status <> 'false_positive')")
UNRESOLVED = "('needs_check', 'confirmed')"
_ZONE_WORDS = ("통로", "자재", "적치", "프레스")


def _period(q: str) -> tuple[str | None, str | None, str]:
    """(시작 SQL식, 끝 SQL식, 설명). 기간 언급이 없으면 (None, None, '전체 기간')."""
    today = "datetime('now', 'localtime', 'start of day', 'utc')"
    if "어제" in q:
        return f"datetime('now', 'localtime', 'start of day', '-1 day', 'utc')", today, "어제"
    if "오늘" in q:
        return today, None, "오늘"
    if re.search(r"지난\s*주|저번\s*주|이번\s*주|일주일|최근\s*7\s*일|주간", q):
        return "datetime('now', '-7 days')", None, "최근 7일"
    if re.search(r"지난\s*달|저번\s*달|이번\s*달|한\s*달|최근\s*30\s*일|월간", q):
        return "datetime('now', '-30 days')", None, "최근 30일"
    return None, None, "전체 기간"


def _time_cond(col: str, start: str | None, end: str | None) -> list[str]:
    out = []
    if start:
        out.append(f"{col} >= {start}")
    if end:
        out.append(f"{col} < {end}")
    return out


def _sector_letter(q: str) -> str | None:
    m = re.search(r"(?<![A-Za-z])([A-Za-z])\s*(?:라인|설비|동|섹터)", q)
    return m.group(1).upper() if m else None


def _where(conds: list[str]) -> str:
    return (" WHERE " + " AND ".join(conds)) if conds else ""


def mock_generate(question: str) -> Generated:
    q = question.strip()
    start, end, period_label = _period(q)
    letter = _sector_letter(q)
    zone_word = next((w for w in _ZONE_WORDS if w in q), None)

    scope_conds, scope_desc = [], []
    if letter:
        scope_conds.append(f"s.name LIKE '{letter}%'")
        scope_desc.append(f"섹터 '{letter}…'")
    if zone_word:
        scope_conds.append(f"z.name LIKE '%{zone_word}%'")
        scope_desc.append(f"구역 '…{zone_word}…'")
    scope = (", ".join(scope_desc) + ", ") if scope_desc else ""
    from_events = ("FROM events e JOIN zones z ON z.id = e.zone_id JOIN sectors s ON s.id = e.sector_id "
                   "JOIN objects o ON o.id = e.object_id")

    # 반복 위반
    if "반복" in q:
        conds = [VIOLATION, *scope_conds, *_time_cond("e.first_seen_at", start, end)]
        sql = (f"SELECT s.name AS sector_name, z.name AS zone_name, "
               f"COALESCE(o.display_name, o.class_name) AS object_name, COUNT(*) AS violation_count, "
               f"MAX(e.last_seen_at) AS last_seen_at {from_events}{_where(conds)} "
               f"GROUP BY e.zone_id, e.object_id HAVING COUNT(*) >= 2 ORDER BY violation_count DESC LIMIT 50")
        return Generated(sql, "mock", f"{scope}{period_label}, 같은 구역·대상 위반 2건 이상 (오탐 제외)")

    # 섹터별 현황
    if "섹터" in q and re.search(r"현황|별|상태|요약", q):
        ic = " AND ".join(["i.sector_id = s.id", *_time_cond("i.captured_at", start, end)])
        ec = " AND ".join(["e.sector_id = s.id", *_time_cond("e.first_seen_at", start, end)])
        sconds = [f"s.name LIKE '{letter}%'"] if letter else []
        sql = (
            "SELECT s.name AS sector_name, "
            f"(SELECT COUNT(*) FROM inspections i WHERE {ic}) AS inspections, "
            f"(SELECT COUNT(*) FROM inspections i WHERE {ic} AND i.status = 'inspection_unavailable') "
            "AS unavailable_inspections, "
            f"(SELECT COUNT(*) FROM events e WHERE {ec}) AS events, "
            f"(SELECT COUNT(*) FROM events e WHERE {ec} AND {VIOLATION}) AS violations, "
            f"(SELECT COUNT(*) FROM events e WHERE {ec} AND e.status IN {UNRESOLVED}) AS unresolved "
            f"FROM sectors s{_where(sconds)} ORDER BY s.id"
        )
        return Generated(sql, "mock", f"{period_label} 섹터별 점검·알람·위반·미처리 건수")

    # 점검 불가 / 장애 카메라
    if re.search(r"점검\s*불가|장애|고장|오류", q):
        ic = " AND ".join(["i.camera_id = c.id", "i.status = 'inspection_unavailable'",
                           *_time_cond("i.captured_at", start, end)])
        conds = [f"s.name LIKE '{letter}%'"] if letter else []
        sql = ("SELECT s.name AS sector_name, c.name AS camera_name, c.status AS camera_status, "
               "c.last_inspected_at, c.last_error, "
               f"(SELECT COUNT(*) FROM inspections i WHERE {ic}) AS unavailable_inspections "
               f"FROM cameras c JOIN sectors s ON s.id = c.sector_id{_where(conds)} "
               "ORDER BY (c.status = 'unavailable') DESC, unavailable_inspections DESC, c.id")
        return Generated(sql, "mock", f"카메라별 상태와 {period_label} 점검 불가 횟수")

    # 알람 목록
    if re.search(r"알람|이벤트", q) and not re.search(r"몇|건수|개수|얼마", q):
        conds = [*scope_conds, *_time_cond("e.first_seen_at", start, end)]
        desc = "최근 알람"
        if re.search(r"미처리|미확인|처리\s*안|안\s*된|남은", q):
            conds.append(f"e.status IN {UNRESOLVED}")
            desc = "미처리 알람"
        sql = ("SELECT e.id AS event_id, s.name AS sector_name, z.name AS zone_name, "
               "COALESCE(o.display_name, o.class_name) AS object_name, e.judgment, e.status, "
               "e.provisional, e.consecutive_count, e.first_seen_at, e.last_seen_at "
               f"{from_events}{_where(conds)} ORDER BY e.last_seen_at DESC, e.id DESC LIMIT 20")
        return Generated(sql, "mock", f"{scope}{period_label} {desc} 최신순 20건")

    # 알람(이벤트) 건수: 위반 언급 없이 알람 수만 물으면 판정 구분 없이 센다
    if re.search(r"알람|이벤트", q) and "위반" not in q:
        conds = [*scope_conds, *_time_cond("e.first_seen_at", start, end)]
        sql = (f"SELECT COUNT(*) AS event_count, SUM(e.status IN {UNRESOLVED}) AS unresolved_count "
               f"{from_events}{_where(conds)}")
        return Generated(sql, "mock", f"{scope}{period_label} 알람 건수와 그중 미처리 건수")

    # 위반 건수
    if "위반" in q:
        conds = [VIOLATION, *scope_conds, *_time_cond("e.first_seen_at", start, end)]
        if "구역별" in q:
            sql = (f"SELECT s.name AS sector_name, z.name AS zone_name, COUNT(*) AS violation_count "
                   f"{from_events}{_where(conds)} GROUP BY z.id ORDER BY violation_count DESC")
            return Generated(sql, "mock", f"{scope}{period_label} 구역별 위반 건수 (오탐 제외)")
        sql = f"SELECT COUNT(*) AS violation_count {from_events}{_where(conds)}"
        return Generated(sql, "mock", f"{scope}{period_label} 위반 건수 (위반 후보·확정, 오탐 제외)")

    raise QueryError(
        "unsupported",
        "모의 변환이 이해하지 못한 질문입니다. LLM 키를 연결하거나 예시처럼 물어보세요: " + " / ".join(EXAMPLES),
    )


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------

def generate_sql(question: str) -> Generated:
    settings = llm_settings()
    if settings:
        return llm_generate(question, settings)
    return mock_generate(question)
