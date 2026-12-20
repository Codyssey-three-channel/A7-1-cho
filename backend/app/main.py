"""FastAPI 진입점. 실행: uvicorn app.main:app --reload (backend/ 에서)"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import config
from .database import SessionLocal
from .detector import get_detector
from .routers import dashboard, events, inspections, query, setup
from .seed import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()  # DB가 없거나 비어 있으면 생성 + 시드
    yield


config.ensure_dirs()
app = FastAPI(title="A7-1 안전선 CV 점검 API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(setup.router)
app.include_router(inspections.router)
app.include_router(events.router)
app.include_router(dashboard.router)
app.include_router(query.router)
app.mount("/api/evidence", StaticFiles(directory=config.EVIDENCE_DIR), name="evidence")


@app.get("/api/health", tags=["health"])
def health():
    db_ok = True
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    try:
        det = get_detector().name
        det_ok = True
    except Exception:
        det, det_ok = None, False
    return {
        "status": "ok" if db_ok and det_ok else "degraded",
        "db": "ok" if db_ok else "error",
        "detector": det,
        "detector_ok": det_ok,
        "confirm_count": config.CONFIRM_COUNT,
        "boundary_margin": config.BOUNDARY_MARGIN,
        "min_confidence": config.MIN_CONFIDENCE,
    }
