"""자연어 조회(Text-to-SQL) API.

POST /api/query        질문 → SQL 생성 → 안전 검사 → 읽기 전용 실행. 생성 SQL을 응답에 포함한다.
GET  /api/query/info   현재 모드(llm/mock), 상한값, 허용 테이블, 예시 질문
GET  /api/query/logs   최근 실행 기록 (query_logs)

오류 응답의 detail은 {"kind", "message", "sql"} 객체다.
    400 rejected(안전장치 거부) / sql_error, 408 timeout, 422 unsupported(모의 변환 미지원), 502 llm_error
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from .. import text_to_sql as T
from ..database import get_db
from ..models import QueryLog

router = APIRouter(prefix="/api/query", tags=["query"])

STATUS_CODE = {"rejected": 400, "sql_error": 400, "timeout": 408, "unsupported": 422, "llm_error": 502}


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def _log(db: Session, **kw) -> None:
    db.add(QueryLog(**kw))
    db.commit()


@router.post("")
def run_query(body: QueryIn, db: Session = Depends(get_db)):
    question = body.question.strip()
    mode = T.current_mode()
    sql = None
    try:
        gen = T.generate_sql(question)
        sql = gen.sql
        safe_sql = T.validate_sql(gen.sql)
        result = T.execute_readonly(safe_sql)
    except T.QueryError as e:
        status = e.kind if e.kind in ("rejected", "unsupported") else "error"
        _log(db, question=question, generated_sql=e.sql or sql, mode=mode, status=status, error=e.message)
        raise HTTPException(STATUS_CODE.get(e.kind, 400),
                            detail={"kind": e.kind, "message": e.message, "sql": e.sql or sql}) from None

    _log(db, question=question, generated_sql=safe_sql, mode=mode, status="ok",
         row_count=len(result.rows), truncated=result.truncated, elapsed_ms=result.elapsed_ms)
    return {
        "question": question,
        "mode": gen.mode,
        "sql": safe_sql,
        "explanation": gen.explanation,
        "columns": result.columns,
        "rows": result.rows,
        "row_count": len(result.rows),
        "truncated": result.truncated,
        "max_rows": config.QUERY_MAX_ROWS,
        "elapsed_ms": result.elapsed_ms,
    }


@router.get("/info")
def query_info():
    settings = T.llm_settings()
    return {
        "mode": "llm" if settings else "mock",
        "model": settings["model"] if settings else None,  # 키 값은 내보내지 않는다
        "max_rows": config.QUERY_MAX_ROWS,
        "timeout_ms": config.QUERY_TIMEOUT_MS,
        "tables": sorted(T.ALLOWED_TABLES),
        "examples": T.EXAMPLES,
    }


@router.get("/logs")
def query_logs(limit: int = Query(20, ge=1, le=200), db: Session = Depends(get_db)):
    logs = db.scalars(select(QueryLog).order_by(QueryLog.id.desc()).limit(limit)).all()
    return [
        {
            "id": q.id, "created_at": _iso(q.created_at), "question": q.question, "sql": q.generated_sql,
            "mode": q.mode, "status": q.status, "error": q.error, "row_count": q.row_count,
            "truncated": q.truncated, "elapsed_ms": q.elapsed_ms,
        }
        for q in logs
    ]
