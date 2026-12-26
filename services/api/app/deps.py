import hashlib
from datetime import datetime, timedelta, timezone
from typing import NoReturn, Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.csrf import ACCESS_COOKIE_NAME, require_cookie_csrf
from app.database import get_db
from app.models import ApiKey, AuthSession, User, Workspace, WorkspaceMember
from app.security import decode_access_token_claims


def _raise_authentication_error(response: Response, detail: str) -> NoReturn:
    response.delete_cookie(
        key=ACCESS_COOKIE_NAME,
        httponly=True,
        secure=get_settings().environment == "production",
        samesite="lax",
        path="/",
    )
    cookie_header = response.headers.get("set-cookie")
    headers = {"set-cookie": cookie_header} if cookie_header else None
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers=headers,
    )


def get_current_user(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
    access_cookie: Optional[str] = Cookie(default=None, alias="marketos_access_token"),
    db: Session = Depends(get_db),
) -> User:
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
    elif access_cookie:
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            require_cookie_csrf(request)
        token = access_cookie
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    try:
        claims = decode_access_token_claims(token)
        user_id = claims["sub"]
    except ValueError as exc:
        try:
            _raise_authentication_error(response, str(exc))
        except HTTPException as auth_error:
            raise auth_error from exc

    session = db.get(AuthSession, claims["jti"])
    if (
        session is None
        or session.user_id != user_id
        or session.revoked_at is not None
        or session.expires_at.replace(tzinfo=session.expires_at.tzinfo or timezone.utc) <= datetime.now(timezone.utc)
    ):
        _raise_authentication_error(response, "Session revoked or expired")

    user = db.get(User, user_id)
    if not user or not user.is_active:
        _raise_authentication_error(response, "User unavailable")
    return user


def get_current_workspace(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Workspace:
    membership = db.scalar(
        select(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(WorkspaceMember.id)
        .limit(1)
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No workspace membership")
    workspace = db.get(Workspace, membership.workspace_id)
    if not workspace:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace unavailable")
    return workspace


def require_workspace_editor(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Workspace:
    from app.models import WorkspaceRole

    workspace = get_current_workspace(user=user, db=db)
    membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if membership is None or membership.role not in (WorkspaceRole.owner, WorkspaceRole.admin, WorkspaceRole.analyst):
        raise HTTPException(status_code=403, detail="Analyst or higher workspace role required")
    return workspace


def ingestion_workspace(
    request: Request,
    response: Response,
    api_key: Optional[str] = Header(default=None, alias="X-MarketOS-Key"),
    authorization: Optional[str] = Header(default=None),
    access_cookie: Optional[str] = Cookie(default=None, alias="marketos_access_token"),
    db: Session = Depends(get_db),
) -> Workspace:
    """Accept a workspace API key, or a signed-in editor. Keys can only add events and feedback."""
    if api_key is None:
        user = get_current_user(request, response, authorization, access_cookie, db)
        return require_workspace_editor(user=user, db=db)
    record = db.scalar(select(ApiKey).where(ApiKey.key_hash == hashlib.sha256(api_key.strip().encode()).hexdigest()))
    workspace = db.get(Workspace, record.workspace_id) if record and record.revoked_at is None else None
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This API key is not valid")
    now = datetime.now(timezone.utc)
    last_used = record.last_used_at
    if last_used is None or last_used.replace(tzinfo=last_used.tzinfo or timezone.utc) < now - timedelta(minutes=1):
        record.last_used_at = now
        db.commit()
    return workspace
