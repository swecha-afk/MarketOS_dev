from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import AuditLog


def record_audit(db: Session, workspace_id: str, user_id: Optional[str], action: str, detail: dict[str, Any]) -> None:
    """Add an audit entry to the caller's transaction. Never pass secrets or raw payloads."""
    db.add(AuditLog(
        workspace_id=workspace_id, user_id=user_id, action=action, detail=detail, created_at=datetime.now(timezone.utc),
    ))
