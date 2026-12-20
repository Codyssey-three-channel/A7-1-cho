"""Text-to-SQL: 안전장치, 모의 변환, LLM 어댑터, API 응답."""

import urllib.error

import pytest
from fastapi.testclient import TestClient

from app import text_to_sql as T
from app.main import app


@pytest.fixture(autouse=True)
def _no_llm_key(monkeypatch):
    # 개발자 셸에 키가 있어도 테스트는 모의 모드로 고정 (실제 API 호출 금지)
    for k in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_TEMPERATURE"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# 정적 검사
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "INSERT INTO sectors (name) VALUES ('x')",
    "UPDATE events SET status = 'action_done'",
    "DELETE FROM events",
    "DROP TABLE events",
    "ALTER TABLE events ADD COLUMN x INT",
    "CREATE TABLE t (a INT)",
    "PRAGMA table_info(events)",
    "ATTACH DATABASE 'x.db' AS x",
    "REPLACE INTO sectors (id, name) VALUES (1, 'x')",
    "SELECT 1; DROP TABLE events",
    "SELECT * FROM events; SELECT * FROM zones",
    "SELECT * FROM events -- 주석",
    "SELECT * FROM events /* 주석 */",
    "WITH x AS (SELECT 1) DELETE FROM events",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM query_logs",
    'SELECT * FROM "query_logs"',
    "SELECT * FROM users",
    "SELECT e.id FROM events e JOIN secrets s ON s.id = e.id",
    "SELECT 'unterminated",
    "",
])
def test_validate_rejects(sql):
    with pytest.raises(T.QueryError) as ei:
        T.validate_sql(sql)
    assert ei.value.kind == "rejected"


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM events",
    "select * from events where status = 'needs_check';",  # 끝 세미콜론 하나는 허용
    "SELECT * FROM actions WHERE reason LIKE '%update; drop -- x%'",  # 문자열 값 안은 검사 제외
    "WITH v AS (SELECT * FROM events) SELECT COUNT(*) FROM v",
    "SELECT s.name, (SELECT COUNT(*) FROM zones z WHERE z.sector_id = s.id) FROM sectors s",
])
def test_validate_accepts(sql):
    assert not T.validate_sql(sql).endswith(";")


# ---------------------------------------------------------------------------
# 읽기 전용 실행 (정적 검사를 건너뛰어도 막히는지)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "DELETE FROM events",
    "UPDATE sectors SET name = 'x'",
    "SELECT name FROM sqlite_master",
    "SELECT * FROM query_logs",
])
def test_execute_blocks_without_static_check(client, sql):
    count = "SELECT (SELECT COUNT(*) FROM sectors) + (SELECT COUNT(*) FROM events)"
    before = T.execute_readonly(count).rows[0][0]
    with pytest.raises(T.QueryError) as ei:
        T.execute_readonly(sql)
    assert ei.value.kind in ("rejected", "sql_error")
    assert T.execute_readonly(count).rows[0][0] == before  # 데이터 그대로
    assert T.execute_readonly("SELECT name FROM sectors LIMIT 1").rows[0][0]


def test_execute_truncates_rows(client):
    res = T.execute_readonly("SELECT id FROM inspections", max_rows=3)
    assert len(res.rows) == 3 and res.truncated and res.columns == ["id"]


def test_execute_timeout(client):
    endless = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT MAX(n) FROM c"
    with pytest.raises(T.QueryError) as ei:
        T.execute_readonly(endless, timeout_ms=50)
    assert ei.value.kind == "timeout"


# ---------------------------------------------------------------------------
# 모의 변환
# ---------------------------------------------------------------------------

def test_mock_violation_count_last_week(client):
    gen = T.mock_generate("지난주 A라인 통로 위반 몇 건이야")
    assert gen.mode == "mock"
    assert "LIKE 'A%'" in gen.sql and "LIKE '%통로%'" in gen.sql and "-7 days" in gen.sql
    res = T.execute_readonly(T.validate_sql(gen.sql))
    assert res.columns == ["violation_count"] and res.rows[0][0] >= 2  # 시드: D-6, D-4, 오늘


@pytest.mark.parametrize("question, column", [
    ("섹터별 현황 보여줘", "sector_name"),
    ("최근 알람 목록", "event_id"),
    ("미처리 알람 보여줘", "event_id"),
    ("오늘 B설비 위반 건수", "violation_count"),
    ("이번 달 구역별 위반 건수", "zone_name"),
    ("반복 위반 구역", "violation_count"),
    ("이번 주 알람 몇 건", "event_count"),
    ("점검 불가 카메라", "camera_name"),
])
def test_mock_patterns_run(client, question, column):
    gen = T.mock_generate(question)
    res = T.execute_readonly(T.validate_sql(gen.sql))
    assert column in res.columns


def test_mock_examples_all_supported(client):
    for q in T.EXAMPLES:
        T.execute_readonly(T.validate_sql(T.mock_generate(q).sql))


def test_mock_unsupported():
    with pytest.raises(T.QueryError) as ei:
        T.mock_generate("오늘 점심 메뉴 뭐야")
    assert ei.value.kind == "unsupported" and "예시" in ei.value.message


# ---------------------------------------------------------------------------
# LLM 어댑터 (네트워크 호출 없이 _post_json 대체)
# ---------------------------------------------------------------------------

def test_llm_adapter_request_and_extract(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.local/v1/")
    seen = {}

    def fake_post(url, body, headers, timeout):
        seen.update(url=url, body=body, headers=headers)
        return {"choices": [{"message": {"content": "```sql\nSELECT COUNT(*) AS n FROM events;\n```"}}]}

    monkeypatch.setattr(T, "_post_json", fake_post)
    assert T.current_mode() == "llm"
    gen = T.generate_sql("알람 몇 건")
    assert gen.sql == "SELECT COUNT(*) AS n FROM events" and gen.mode == "llm"
    assert seen["url"] == "http://llm.local/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer test-key"
    assert seen["body"]["model"] == T.DEFAULT_MODEL and seen["body"]["temperature"] == 0
    system = seen["body"]["messages"][0]["content"]
    assert "events(" in system and "first_seen_at" in system and "A 주통로" in system
    assert "query_logs" not in system


def test_llm_error_hides_key(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "secret-test-key")

    def fail(*_a, **_k):
        raise urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)

    monkeypatch.setattr(T, "_post_json", fail)
    r = client.post("/api/query", json={"question": "알람 몇 건"})
    assert r.status_code == 502
    assert r.json()["detail"]["kind"] == "llm_error"
    assert "secret-test-key" not in r.text


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def test_api_query_ok_and_logged(client):
    r = client.post("/api/query", json={"question": "지난주 A라인 통로 위반 몇 건이야"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "mock" and body["sql"].startswith("SELECT")
    assert body["columns"] == ["violation_count"] and body["row_count"] == 1
    assert body["truncated"] is False and body["explanation"]

    logs = client.get("/api/query/logs", params={"limit": 1}).json()
    assert logs[0]["status"] == "ok" and logs[0]["sql"] == body["sql"]


def test_api_rejects_generated_write_sql(client, monkeypatch):
    before = client.get("/api/events").json()
    monkeypatch.setattr(T, "generate_sql", lambda q: T.Generated("DROP TABLE events", "llm"))
    r = client.post("/api/query", json={"question": "다 지워"})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["kind"] == "rejected" and detail["sql"] == "DROP TABLE events"
    assert client.get("/api/events").json() == before
    assert client.get("/api/query/logs").json()[0]["status"] == "rejected"


def test_api_unsupported_and_validation(client):
    r = client.post("/api/query", json={"question": "날씨 어때"})
    assert r.status_code == 422 and r.json()["detail"]["kind"] == "unsupported"
    assert client.post("/api/query", json={"question": ""}).status_code == 422


def test_api_info(client):
    info = client.get("/api/query/info").json()
    assert info["mode"] == "mock" and info["model"] is None
    assert "events" in info["tables"] and "query_logs" not in info["tables"]
    assert info["examples"]
