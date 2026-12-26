from datetime import datetime
from typing import Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_workspace, ingestion_workspace
from app.models import FeedbackRecord, Product, Workspace
from app.schemas import (
    FeedbackBatchCreate,
    FeedbackClusterRead,
    FeedbackCreate,
    FeedbackIngestResult,
    FeedbackPage,
    FeedbackRead,
    FeedbackSearchHit,
)
from app.services.diagnostics import as_utc
from app.services.feedback_processing import aggregate_feedback_clusters, process_feedback_text
from app.services.semantic_search import MAX_CORPUS, HybridIndex, SearchDocument

router = APIRouter(prefix="/feedback", tags=["feedback"])


def ensure_product(product_id: str, workspace: Workspace, db: Session) -> Product:
    product = db.scalar(select(Product).where(Product.id == product_id, Product.workspace_id == workspace.id))
    if product is None:
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")
    return product


def process_record(product_id: str, workspace_id: str, payload: FeedbackCreate) -> FeedbackRecord:
    processed = process_feedback_text(payload.text)
    return FeedbackRecord(
        workspace_id=workspace_id,
        product_id=product_id,
        feedback_id=payload.feedback_id,
        source=payload.source,
        text=payload.text,
        submitted_at=payload.submitted_at,
        is_synthetic=payload.is_synthetic,
        sentiment=processed["sentiment"],
        sentiment_confidence=processed["sentiment_confidence"],
        primary_topic=processed["primary_topic"],
        topics=processed["topics"],
        issue_category=processed["issue_category"],
        feature_key=processed["feature_key"],
        feature_confidence=processed["feature_confidence"],
        processing_status="processed",
        processing_error=None,
        summary=processed["summary"],
        metadata_=payload.metadata,
    )


def ingest_feedback_records(db: Session, workspace_id: str, product_id: str, items: Sequence[FeedbackCreate]) -> int:
    """Add the records whose IDs are new to the workspace. The caller commits."""
    # IDs are unique per workspace, so a clash with another product is a duplicate too.
    seen = set(db.scalars(select(FeedbackRecord.feedback_id).where(
        FeedbackRecord.workspace_id == workspace_id, FeedbackRecord.feedback_id.in_([item.feedback_id for item in items]))))
    inserted = 0
    for item in items:
        if item.feedback_id not in seen:
            seen.add(item.feedback_id)
            db.add(process_record(product_id, workspace_id, item))
            inserted += 1
    db.flush()
    return inserted


@router.post("", response_model=FeedbackIngestResult, status_code=201)
def ingest_feedback(
    product_id: str,
    payload: FeedbackCreate,
    workspace: Workspace = Depends(ingestion_workspace),
    db: Session = Depends(get_db),
) -> FeedbackIngestResult:
    ensure_product(product_id, workspace, db)
    record = process_record(product_id, workspace.id, payload)
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Feedback ID already exists") from exc
    return FeedbackIngestResult(input_count=1, inserted_count=1, duplicate_count=0)


@router.post("/batch", response_model=FeedbackIngestResult)
def ingest_feedback_batch(
    product_id: str,
    payload: FeedbackBatchCreate,
    workspace: Workspace = Depends(ingestion_workspace),
    db: Session = Depends(get_db),
) -> FeedbackIngestResult:
    ensure_product(product_id, workspace, db)
    inserted = ingest_feedback_records(db, workspace.id, product_id, payload.feedback)
    db.commit()
    return FeedbackIngestResult(
        input_count=len(payload.feedback), inserted_count=inserted, duplicate_count=len(payload.feedback) - inserted)


@router.get("", response_model=FeedbackPage)
def list_feedback(
    product_id: str,
    source: Optional[str] = None,
    sentiment: Optional[str] = Query(default=None, pattern=r"^(positive|neutral|negative)$"),
    topic: Optional[str] = None,
    feature_key: Optional[str] = None,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> FeedbackPage:
    ensure_product(product_id, workspace, db)
    filters = [FeedbackRecord.workspace_id == workspace.id, FeedbackRecord.product_id == product_id]
    if source:
        filters.append(FeedbackRecord.source == source)
    if sentiment:
        filters.append(FeedbackRecord.sentiment == sentiment)
    if topic:
        filters.append(FeedbackRecord.primary_topic == topic)
    if feature_key:
        filters.append(FeedbackRecord.feature_key == feature_key)
    if start_at:
        filters.append(FeedbackRecord.submitted_at >= start_at)
    if end_at:
        filters.append(FeedbackRecord.submitted_at <= end_at)
    total = db.scalar(select(func.count()).select_from(FeedbackRecord).where(*filters)) or 0
    items = list(db.scalars(select(FeedbackRecord).where(*filters).order_by(FeedbackRecord.submitted_at.desc()).limit(limit).offset(offset)).all())
    return FeedbackPage(
        items=[
            FeedbackRead.model_validate({**item.__dict__, "metadata": item.metadata_})
            for item in items
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/search", response_model=list[FeedbackSearchHit])
def search_feedback(
    product_id: str,
    q: str = Query(min_length=2, max_length=300),
    sentiment: Optional[str] = Query(default=None, pattern=r"^(positive|neutral|negative)$"),
    limit: int = Query(default=20, ge=1, le=50),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[FeedbackSearchHit]:
    """Search the most recent feedback by meaning and by words. Scores are rankings, not probabilities."""
    ensure_product(product_id, workspace, db)
    filters = [FeedbackRecord.workspace_id == workspace.id, FeedbackRecord.product_id == product_id]
    if sentiment:
        filters.append(FeedbackRecord.sentiment == sentiment)
    records = db.scalars(
        select(FeedbackRecord).where(*filters).order_by(FeedbackRecord.submitted_at.desc()).limit(MAX_CORPUS)
    ).all()
    by_id = {record.id: record for record in records}
    index = HybridIndex([SearchDocument(id=r.id, text=r.text, submitted_at=as_utc(r.submitted_at)) for r in records])
    return [
        FeedbackSearchHit(
            score=hit.score, passage=hit.passage, matched_words=hit.lexical_rank is not None, matched_meaning=hit.vector_rank is not None,
            feedback=FeedbackRead.model_validate({**by_id[hit.document.id].__dict__, "metadata": by_id[hit.document.id].metadata_}),
        )
        for hit in index.search(q, limit=limit)
    ]


@router.get("/{feedback_record_id}", response_model=FeedbackRead)
def get_feedback(
    feedback_record_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> FeedbackRead:
    record = db.get(FeedbackRecord, feedback_record_id)
    if record is None or record.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Feedback record is unavailable")
    return FeedbackRead.model_validate({**record.__dict__, "metadata": record.metadata_})


@router.get("/clusters/list", response_model=list[FeedbackClusterRead])
def get_clusters(
    product_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[FeedbackClusterRead]:
    ensure_product(product_id, workspace, db)
    records = db.scalars(
        select(FeedbackRecord).where(
            FeedbackRecord.workspace_id == workspace.id,
            FeedbackRecord.product_id == product_id,
        )
    ).all()
    payload = [
        {
            "feedback_id": record.feedback_id,
            "text": record.text,
            "sentiment": record.sentiment,
            "primary_topic": record.primary_topic,
            "submitted_at": record.submitted_at,
        }
        for record in records
    ]
    clusters = aggregate_feedback_clusters(payload)
    return [
        FeedbackClusterRead(
            id=f"cluster-{index}",
            workspace_id=workspace.id,
            product_id=product_id,
            title=item["title"],
            description=item["description"],
            primary_topic=item["primary_topic"],
            dominant_sentiment=item["dominant_sentiment"],
            feedback_count=item["feedback_count"],
            representative_feedback=item["representative_feedback"],
            first_seen_at=item["first_seen_at"],
            latest_at=item["latest_at"],
        )
        for index, item in enumerate(clusters)
    ]
