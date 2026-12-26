import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.csrf import (
    ACCESS_COOKIE_NAME,
    clear_csrf_cookie,
    issue_csrf_token,
    require_cookie_csrf,
)
from app.database import get_db
from app.deps import get_current_user
from app.models import AuthSession, User, Workspace, WorkspaceMember, WorkspaceRole
from app.schemas import LoginRequest, RegistrationRequest, TokenResponse, UserRead
from app.config import get_settings
from app.rate_limit import rate_limit
from app.security import (
    access_token_max_age,
    create_access_token,
    decode_access_token_claims,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def set_access_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=token,
        max_age=access_token_max_age(),
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


def clear_access_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=ACCESS_COOKIE_NAME,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


def record_auth_session(db: Session, user_id: str, token: str) -> None:
    claims = decode_access_token_claims(token)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=get_settings().access_token_expire_minutes)
    db.add(AuthSession(id=claims["jti"], user_id=user_id, expires_at=expires_at))
    db.commit()


def workspace_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "workspace"


@router.post(
    "/register",
    response_model=TokenResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register", 20))],
)
def register(
    payload: RegistrationRequest,
    request: Request,
    response: Response,
    cookie_auth: bool = Header(default=False, alias="X-MarketOS-Cookie-Auth"),
    db: Session = Depends(get_db),
) -> TokenResponse:
    require_cookie_csrf(request)
    existing = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    workspace_id = str(uuid4())
    workspace = Workspace(id=workspace_id, name=payload.workspace_name, slug=workspace_slug(payload.workspace_name))
    if db.scalar(select(Workspace).where(Workspace.slug == workspace.slug)):
        workspace.slug = f"{workspace.slug}-{workspace_id[:8]}"

    user = User(
        email=str(payload.email).lower(),
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
    )
    db.add_all([workspace, user])
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.owner))
    db.commit()
    db.refresh(user)
    db.refresh(workspace)

    token = create_access_token(user.id)
    record_auth_session(db, user.id, token)
    set_access_cookie(response, token)
    csrf_token = issue_csrf_token(request, response)
    return TokenResponse(
        access_token=None if cookie_auth else token,
        csrf_token=csrf_token,
        user=UserRead.model_validate(user),
        workspace=workspace,
    )


@router.post(
    "/login", response_model=TokenResponse, response_model_exclude_none=True, dependencies=[Depends(rate_limit("login", 20))]
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    cookie_auth: bool = Header(default=False, alias="X-MarketOS-Cookie-Auth"),
    db: Session = Depends(get_db),
) -> TokenResponse:
    require_cookie_csrf(request)
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    membership = db.scalar(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id))
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No workspace membership")
    workspace = db.get(Workspace, membership.workspace_id)
    if not workspace:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace unavailable")

    token = create_access_token(user.id)
    record_auth_session(db, user.id, token)
    set_access_cookie(response, token)
    csrf_token = issue_csrf_token(request, response)
    return TokenResponse(
        access_token=None if cookie_auth else token,
        csrf_token=csrf_token,
        user=UserRead.model_validate(user),
        workspace=workspace,
    )


@router.get("/csrf")
def csrf_token(request: Request, response: Response) -> dict[str, str]:
    return {"csrf_token": issue_csrf_token(request, response)}


@router.get("/me", response_model=UserRead)
def me(user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> Response:
    bearer_logout = bool(authorization and authorization.startswith("Bearer "))
    if not bearer_logout:
        require_cookie_csrf(request)
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
    elif "marketos_access_token" in request.cookies:
        token = request.cookies["marketos_access_token"]
    if token:
        try:
            claims = decode_access_token_claims(token)
            session = db.get(AuthSession, claims["jti"])
            if session is not None and session.revoked_at is None:
                session.revoked_at = datetime.now(timezone.utc)
                db.commit()
        except ValueError:
            pass
    clear_access_cookie(response)
    clear_csrf_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
