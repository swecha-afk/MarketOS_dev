from fastapi import APIRouter, Depends, Response
from redis import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness. Redis is optional: without it, rate limits are counted per process."""
    try:
        client = Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.25, socket_timeout=0.25)
        redis_status = "connected" if client.ping() else "unavailable"
    except Exception:
        redis_status = "unavailable"
    return {"status": "ok", "service": "marketos-api", "redis": redis_status}


@router.get("/ready")
def ready(response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    """Readiness: the database answers."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        response.status_code = 503
        return {"status": "unavailable", "database": "unavailable"}
    return {"status": "ok", "database": "connected"}
