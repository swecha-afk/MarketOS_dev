import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes.feedback import ensure_product, ingest_feedback_records
from app.audit import record_audit
from app.database import get_db
from app.deps import get_current_user, get_current_workspace, require_workspace_editor
from app.models import ApiKey, AuditLog, Product, User, Workspace
from app.rate_limit import rate_limit
from app.schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRead,
    AuditEntry,
    CsvImport,
    CsvImportResult,
    GitHubSyncRequest,
    GitHubSyncResult,
)
from app.services.csv_import import parse
from app.services.event_ingestion import ingest_events
from app.services.github_sync import GitHubSyncError, apply_webhook, signature_is_valid, sync_repository, webhook_secret

router = APIRouter(tags=["integrations"])
MAX_WEBHOOK_BYTES = 5_000_000


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=201)
def create_api_key(
    payload: ApiKeyCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    key = f"mk_{secrets.token_urlsafe(32)}"
    record = ApiKey(
        workspace_id=workspace.id, name=payload.name.strip(), prefix=key[:9],
        key_hash=hashlib.sha256(key.encode()).hexdigest(), created_at=datetime.now(timezone.utc),
    )
    db.add(record)
    db.flush()
    record_audit(db, workspace.id, user.id, "api_key.create", {"name": record.name, "prefix": record.prefix})
    db.commit()
    return {**ApiKeyRead.model_validate(record).model_dump(), "key": key}


@router.get("/api-keys", response_model=list[ApiKeyRead])
def list_api_keys(workspace: Workspace = Depends(get_current_workspace), db: Session = Depends(get_db)) -> list[ApiKey]:
    return list(db.scalars(select(ApiKey).where(ApiKey.workspace_id == workspace.id).order_by(ApiKey.created_at.desc())))


@router.delete("/api-keys/{key_id}", status_code=204)
def revoke_api_key(
    key_id: str,
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    record = db.get(ApiKey, key_id)
    if record is None or record.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="API key is unavailable")
    if record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)
        record_audit(db, workspace.id, user.id, "api_key.revoke", {"name": record.name, "prefix": record.prefix})
        db.commit()


@router.get("/audit-log", response_model=list[AuditEntry])
def list_audit_log(
    limit: int = Query(default=50, ge=1, le=200),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[AuditLog]:
    return list(db.scalars(
        select(AuditLog).where(AuditLog.workspace_id == workspace.id).order_by(AuditLog.created_at.desc()).limit(limit)))


@router.post("/imports/csv", response_model=CsvImportResult, dependencies=[Depends(rate_limit("import", 20))])
def import_csv(
    product_id: str,
    payload: CsvImport,
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CsvImportResult:
    ensure_product(product_id, workspace, db)
    try:
        items, errors, rows = parse(payload.kind, payload.content, product_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    inserted = 0
    for start in range(0, len(items), 1000):
        chunk = items[start:start + 1000]
        inserted += (ingest_events(db, workspace.id, chunk)[0] if payload.kind == "events"
                     else ingest_feedback_records(db, workspace.id, product_id, chunk))
    record_audit(db, workspace.id, user.id, "import.csv", {"kind": payload.kind, "rows": rows, "inserted": inserted})
    db.commit()
    return CsvImportResult(
        rows=rows, inserted=inserted, duplicates=len(items) - inserted, rejected=len(errors), errors=errors[:20])


@router.post("/integrations/github/sync", response_model=GitHubSyncResult, dependencies=[Depends(rate_limit("github", 10))])
def sync_github(
    product_id: str,
    payload: GitHubSyncRequest,
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GitHubSyncResult:
    """Read releases and merged pull requests once. The token is used for this request and never stored."""
    ensure_product(product_id, workspace, db)
    try:
        releases, pulls = sync_repository(
            db, workspace_id=workspace.id, product_id=product_id, repository=payload.repository,
            token=payload.token.get_secret_value() if payload.token else None)
    except GitHubSyncError as exc:
        db.rollback()
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record_audit(db, workspace.id, user.id, "github.sync", {"repository": payload.repository, "releases": releases, "pull_requests": pulls})
    db.commit()
    return GitHubSyncResult(
        releases_added=releases, pull_requests_added=pulls,
        note="GitHub's publication time is used as the deployment time. Add a deployment webhook if rollout happens later.")


@router.get("/integrations/github/webhook/{product_id}")
def github_webhook_settings(
    product_id: str, workspace: Workspace = Depends(require_workspace_editor), db: Session = Depends(get_db)
) -> dict[str, str]:
    ensure_product(product_id, workspace, db)
    return {"path": f"/api/v1/integrations/github/webhook/{product_id}", "secret": webhook_secret(product_id),
            "events": "release, pull_request, deployment_status"}


@router.post("/integrations/github/webhook/{product_id}", dependencies=[Depends(rate_limit("webhook", 120))])
async def github_webhook(
    product_id: str,
    request: Request,
    event: str = Header(alias="X-GitHub-Event"),
    signature: Optional[str] = Header(default=None, alias="X-Hub-Signature-256"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Payload is too large")
    if not signature_is_valid(product_id, body, signature):
        raise HTTPException(status_code=401, detail="Signature does not match")

    def handle() -> str:
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Product is unavailable")
        try:
            result = apply_webhook(db, workspace_id=product.workspace_id, product_id=product_id, event=event, payload=json.loads(body))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail="The payload isn't in the expected GitHub format") from exc
        record_audit(db, product.workspace_id, None, "github.webhook", {"event": event[:60], "result": result})
        db.commit()
        return result

    return {"result": await run_in_threadpool(handle)}
