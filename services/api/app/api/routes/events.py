from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_workspace, ingestion_workspace
from app.models import ProductEvent, Workspace
from app.schemas import (
    BatchProductEvents,
    EventIngestResult,
    ProductEventCreate,
    ProductEventPage,
)
from app.services.event_ingestion import UnknownProductError, ingest_events

router = APIRouter(prefix="/events", tags=["events"])


def ingest(
    events: list[ProductEventCreate],
    workspace: Workspace,
    db: Session,
) -> EventIngestResult:
    try:
        inserted, duplicate = ingest_events(db, workspace.id, events)
    except UnknownProductError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return EventIngestResult(
        input_count=len(events),
        inserted_count=inserted,
        duplicate_count=duplicate,
    )


@router.post("", response_model=EventIngestResult, status_code=201)
def ingest_single_event(
    event: ProductEventCreate,
    workspace: Workspace = Depends(ingestion_workspace),
    db: Session = Depends(get_db),
) -> EventIngestResult:
    return ingest([event], workspace, db)


@router.post("/batch", response_model=EventIngestResult, status_code=200)
def ingest_event_batch(
    payload: BatchProductEvents,
    workspace: Workspace = Depends(ingestion_workspace),
    db: Session = Depends(get_db),
) -> EventIngestResult:
    valid_events = []
    invalid_errors = []
    for index, raw_event in enumerate(payload.events):
        try:
            valid_events.append(ProductEventCreate.model_validate(raw_event))
        except ValidationError as exc:
            invalid_errors.append(
                {
                    "index": index,
                    "errors": [
                        {
                            "type": error["type"],
                            "loc": list(error["loc"]),
                            "msg": error["msg"],
                        }
                        for error in exc.errors(include_input=False)
                    ],
                }
            )
    if valid_events:
        result = ingest(valid_events, workspace, db)
    else:
        result = EventIngestResult(input_count=0, inserted_count=0, duplicate_count=0)
    if invalid_errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Batch contained invalid events",
                "invalid_events": invalid_errors,
                "inserted_count": result.inserted_count,
                "duplicate_count": result.duplicate_count,
            },
        )
    return EventIngestResult(
        input_count=len(payload.events),
        inserted_count=result.inserted_count,
        duplicate_count=result.duplicate_count,
    )


@router.get("", response_model=ProductEventPage)
def list_events(
    product_id: Optional[str] = Query(default=None, min_length=1, max_length=36),
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> ProductEventPage:
    if start_at is not None:
        if start_at.tzinfo is None or start_at.utcoffset() is None:
            raise HTTPException(status_code=422, detail="start_at must include a timezone")
        start_at = start_at.astimezone(timezone.utc)
    if end_at is not None:
        if end_at.tzinfo is None or end_at.utcoffset() is None:
            raise HTTPException(status_code=422, detail="end_at must include a timezone")
        end_at = end_at.astimezone(timezone.utc)
    if start_at and end_at and start_at > end_at:
        raise HTTPException(status_code=422, detail="start_at must not be after end_at")

    filters = [ProductEvent.workspace_id == workspace.id]
    if product_id:
        filters.append(ProductEvent.product_id == product_id)
    if start_at:
        filters.append(ProductEvent.event_timestamp >= start_at)
    if end_at:
        filters.append(ProductEvent.event_timestamp <= end_at)

    total = db.scalar(select(func.count()).select_from(ProductEvent).where(*filters)) or 0
    items = db.scalars(
        select(ProductEvent)
        .where(*filters)
        .order_by(ProductEvent.event_timestamp.desc(), ProductEvent.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ProductEventPage(items=list(items), total=total, limit=limit, offset=offset)
