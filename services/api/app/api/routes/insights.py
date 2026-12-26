"""Overview, sample data and the built-in quality evaluation."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.routes.auth import record_auth_session, set_access_cookie
from app.api.routes.feedback import ensure_product
from app.api.routes.investigations import load_catalog
from app.audit import record_audit
from app.config import get_settings
from app.csrf import issue_csrf_token, require_cookie_csrf
from app.database import get_db
from app.deps import get_current_user, get_current_workspace, require_workspace_editor
from app.models import User, Workspace, WorkspaceMember, WorkspaceRole
from app.rate_limit import rate_limit
from app.schemas import DemoResult, TokenResponse, UserRead
from app.security import create_access_token, hash_password
from app.services.demo_data import DEMO_SLUG, seed_demo
from app.services.evaluation import score_cases
from app.services.investigation_graph import run_investigation_graph
from app.services.llm_provider import LocalRulesProvider, provider_name
from app.services.overview import build_overview
from app.services.question_interpretation import build_context, validate_intent

router = APIRouter(tags=["insights"])
GUEST_LIFETIME = timedelta(hours=24)


@router.get("/overview")
def get_overview(
    product_id: str, workspace: Workspace = Depends(get_current_workspace), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ensure_product(product_id, workspace, db)
    return build_overview(db, workspace_id=workspace.id, product_id=product_id)


@router.get("/config")
def public_config() -> dict[str, Any]:
    """Non-secret settings the sign-in page needs."""
    settings = get_settings()
    return {"demo_mode": settings.demo_mode, "interpreter": "gemini" if (
        settings.llm_provider == "gemini" or settings.llm_provider == "auto" and settings.gemini_api_key) else "rules"}


@router.post("/demo/seed", response_model=DemoResult, status_code=201, dependencies=[Depends(rate_limit("seed", 10))])
def seed_sample_product(
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DemoResult:
    """Add the ShopEase sample product to this workspace. Nothing that exists is changed."""
    try:
        product, counts = seed_demo(db, workspace.id)
        record_audit(db, workspace.id, user.id, "demo.seed", counts)
        db.commit()
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="The ShopEase sample product already exists in this workspace.") from exc
    return DemoResult(product_id=product.id, counts=counts)


@router.post("/demo/session", response_model=TokenResponse, response_model_exclude_none=True, status_code=201,
             dependencies=[Depends(rate_limit("demo", 5))])
def start_demo_session(request: Request, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    """Open a private, temporary workspace with sample data. Only in demo mode."""
    if not get_settings().demo_mode:
        raise HTTPException(status_code=404, detail="Demo mode is off")
    require_cookie_csrf(request)
    _remove_expired_guests(db)
    identifier = str(uuid4())
    workspace = Workspace(id=identifier, name="Demo workspace", slug=f"guest-{identifier}")
    user = User(email=f"guest-{identifier}@demo.invalid", full_name="Demo guest", password_hash=hash_password(secrets.token_urlsafe(24)))
    db.add_all([workspace, user])
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.owner))
    seed_demo(db, workspace.id)
    db.commit()
    token = create_access_token(user.id)
    record_auth_session(db, user.id, token)
    set_access_cookie(response, token)
    return TokenResponse(csrf_token=issue_csrf_token(request, response), user=UserRead.model_validate(user), workspace=workspace)


def _remove_expired_guests(db: Session) -> None:
    """Delete guest workspaces made by this endpoint more than a day ago. Real accounts never match."""
    cutoff = datetime.now(timezone.utc) - GUEST_LIFETIME
    for guest in db.scalars(select(User).where(User.email.like("guest-%@demo.invalid"), User.created_at < cutoff).limit(20)):
        workspace = db.get(Workspace, guest.email.removeprefix("guest-").removesuffix("@demo.invalid"))
        if workspace is not None and workspace.slug == f"guest-{workspace.id}":
            db.execute(Workspace.__table__.delete().where(Workspace.id == workspace.id))
        db.execute(User.__table__.delete().where(User.id == guest.id))
    db.commit()


@router.post("/quality/run", dependencies=[Depends(rate_limit("quality", 6))])
def run_quality_check(
    product_id: str, workspace: Workspace = Depends(get_current_workspace), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Score the rule-based interpreter and the investigator against the labelled ShopEase questions."""
    product = ensure_product(product_id, workspace, db)
    if product.slug != DEMO_SLUG:
        raise HTTPException(status_code=409, detail="The labelled questions only apply to the ShopEase sample product.")
    result = evaluate_product(db, workspace, product_id)
    db.rollback()
    return result


def evaluate_product(db: Session, workspace: Workspace, product_id: str) -> dict[str, Any]:
    catalog = load_catalog(db, workspace, product_id)
    provider = LocalRulesProvider()

    def investigate(question: str):
        context = build_context(
            product_name=catalog.product.name, product_slug=catalog.product.slug, features=catalog.features, releases=catalog.releases,
            allowed_event_names=catalog.event_names, experiments=catalog.experiments, undeployed_release_ids=catalog.undeployed_release_ids)
        intent = validate_intent(
            provider.interpret(question, context), features=catalog.features, releases=catalog.releases,
            allowed_event_names=catalog.event_names, experiments=catalog.experiments)
        response, _ = run_investigation_graph(
            db, workspace_id=workspace.id, product_id=product_id, question=question, intent=intent, features=catalog.features,
            allowed_event_names=set(catalog.event_names), interpreter=provider_name(provider))
        return intent, response

    return {"interpreter": provider_name(provider), "evaluated_at": datetime.now(timezone.utc).isoformat(),
            **score_cases(db, product_id, workspace.id, investigate)}
