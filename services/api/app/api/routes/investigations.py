import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.database import get_db
from app.deps import get_current_user, get_current_workspace, require_workspace_editor
from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Experiment,
    FeedbackRecord,
    Investigation,
    InvestigationCheckpoint,
    Product,
    ProductEvent,
    ProductFeature,
    Release,
    User,
    Workspace,
)
from app.rate_limit import rate_limit
from app.schemas import (
    InvestigationFeedback,
    InvestigationPage,
    InvestigationQuestionIntent,
    InvestigationQuestionInterpretation,
    InvestigationQuestionRequest,
    InvestigationRunRequest,
    InvestigationRunResponse,
    InvestigationSummary,
    InvestigationUserInput,
)
from app.services.funnel_analytics import sequential_funnel_counts
from app.services.investigation_graph import Checkpoint, run_investigation_graph
from app.services.llm_provider import (
    LLMConfigurationError,
    LLMProvider,
    LLMProviderError,
    LLMProviderTimeoutError,
    get_llm_provider,
    provider_name,
)
from app.services.question_interpretation import (
    InvalidQuestionInterpretation,
    interpret_question,
    validate_intent,
)

router = APIRouter(prefix="/investigations", tags=["investigations"])


@dataclass
class Catalog:
    product: Product
    features: list[ProductFeature]
    releases: list[Release]
    undeployed_release_ids: list[str]
    experiments: list[Experiment]
    event_names: list[str]


def load_catalog(db: Session, workspace: Workspace, product_id: str) -> Catalog:
    product = db.scalar(select(Product).where(Product.id == product_id, Product.workspace_id == workspace.id))
    if product is None:
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")

    def scoped(model, *order):
        return list(db.scalars(
            select(model).where(model.workspace_id == workspace.id, model.product_id == product.id)
            .order_by(*order).limit(50)
        ))

    releases = scoped(Release, Release.released_at.desc(), Release.id)
    deployed = set(db.scalars(
        select(Deployment.release_id).where(
            Deployment.release_id.in_([release.id for release in releases]),
            Deployment.environment == DeploymentEnvironment.production,
            Deployment.status.in_([DeploymentStatus.succeeded, DeploymentStatus.in_progress, DeploymentStatus.rolled_back]),
        )
    )) if releases else set()
    return Catalog(
        product=product,
        features=scoped(ProductFeature, ProductFeature.key),
        releases=releases,
        undeployed_release_ids=[release.id for release in releases if release.id not in deployed],
        experiments=scoped(Experiment, Experiment.start_at.desc(), Experiment.id),
        event_names=list(db.scalars(
            select(ProductEvent.event_name)
            .where(ProductEvent.workspace_id == workspace.id, ProductEvent.product_id == product.id)
            .distinct().order_by(ProductEvent.event_name).limit(200)
        )),
    )


async def interpret(question: str, catalog: Catalog, provider: LLMProvider) -> InvestigationQuestionIntent:
    """Run the provider, mapping its failures to HTTP errors. Invalid output is left to the caller."""
    try:
        return await interpret_question(
            question=question, product_name=catalog.product.name, product_slug=catalog.product.slug,
            features=catalog.features, releases=catalog.releases, provider=provider,
            allowed_event_names=catalog.event_names, experiments=catalog.experiments,
            undeployed_release_ids=catalog.undeployed_release_ids,
        )
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except LLMProviderTimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except LLMProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


def save_investigation(
    db: Session, *, workspace: Workspace, user: User, response: InvestigationRunResponse,
    checkpoints: list[Checkpoint], duration_ms: int,
) -> InvestigationRunResponse:
    record = Investigation(
        workspace_id=workspace.id, product_id=response.user_input.product_id, created_by=user.id,
        question=response.user_input.question, status=response.status, headline=(response.headline or "")[:1000] or None,
        interpreter=response.interpreter or "unknown", result={}, duration_ms=duration_ms, created_at=datetime.now(timezone.utc),
    )
    db.add(record)
    db.flush()
    response.id, response.created_at, response.duration_ms = record.id, record.created_at, duration_ms
    record.result = response.model_dump(mode="json")
    db.add_all(
        InvestigationCheckpoint(
            investigation_id=record.id, sequence=index, node=item.node, status=item.status,
            detail=item.detail, duration_ms=item.duration_ms, state=item.state,
        )
        for index, item in enumerate(checkpoints, start=1)
    )
    record_audit(db, workspace.id, user.id, "investigation.run", {"investigation_id": record.id, "status": response.status})
    db.commit()
    return response


@router.post("/interpret", response_model=InvestigationQuestionInterpretation)
async def interpret_investigation_question(
    payload: InvestigationQuestionRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
    provider: LLMProvider = Depends(get_llm_provider),
) -> InvestigationQuestionInterpretation:
    catalog = await run_in_threadpool(load_catalog, db, workspace, payload.product_id)
    try:
        interpretation = await interpret(payload.question, catalog, provider)
    except InvalidQuestionInterpretation as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return InvestigationQuestionInterpretation(
        product_id=catalog.product.id,
        product_name=catalog.product.name,
        interpretation=interpretation,
        evidence_retrieved=False,
        grounding_notice=(
            "This is a proposed interpretation of user intent. No database evidence was "
            "retrieved or verified by this endpoint; hypotheses are not findings."
        ),
    )


@router.post("/run", response_model=InvestigationRunResponse, dependencies=[Depends(rate_limit("investigate", 30))])
async def run_investigation(
    payload: InvestigationRunRequest,
    user: User = Depends(get_current_user),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
    provider: LLMProvider = Depends(get_llm_provider),
) -> InvestigationRunResponse:
    catalog = await run_in_threadpool(load_catalog, db, workspace, payload.product_id)
    began = time.perf_counter()
    name = provider_name(provider)
    try:
        intent = await interpret(payload.question, catalog, provider)
    except InvalidQuestionInterpretation:
        response = InvestigationRunResponse(
            status="clarification_required",
            headline="More detail is needed before anything can be measured.",
            interpreter=name,
            user_input=InvestigationUserInput(product_id=catalog.product.id, question=payload.question),
            clarification_questions=[
                "The request could not be mapped safely to the selected product's supported metrics and catalog. "
                "Please clarify the metric, event, feature, or release."
            ],
            limitations=[
                "No analytics were queried because the interpretation did not pass catalog and schema validation.",
                "Model-generated hypotheses are proposals, not findings.",
            ],
        )
        return await run_in_threadpool(
            save_investigation, db, workspace=workspace, user=user, response=response, checkpoints=[],
            duration_ms=round((time.perf_counter() - began) * 1000),
        )
    interpret_ms = (time.perf_counter() - began) * 1000
    return await run_in_threadpool(
        execute, db, workspace=workspace, user=user, catalog=catalog, question=payload.question, intent=intent,
        interpreter=name, interpret_ms=interpret_ms, began=began,
    )


def execute(
    db: Session, *, workspace: Workspace, user: User, catalog: Catalog, question: str,
    intent: InvestigationQuestionIntent, interpreter: str, interpret_ms: float, began: float,
) -> InvestigationRunResponse:
    response, checkpoints = run_investigation_graph(
        db, workspace_id=workspace.id, product_id=catalog.product.id, question=question, intent=intent,
        features=catalog.features, allowed_event_names=set(catalog.event_names), interpreter=interpreter, interpret_ms=interpret_ms,
    )
    return save_investigation(
        db, workspace=workspace, user=user, response=response, checkpoints=checkpoints,
        duration_ms=round((time.perf_counter() - began) * 1000),
    )


def get_owned(db: Session, workspace: Workspace, investigation_id: str) -> Investigation:
    record = db.get(Investigation, investigation_id)
    if record is None or record.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Investigation is unavailable")
    return record


@router.get("", response_model=InvestigationPage)
def list_investigations(
    product_id: Optional[str] = None,
    search: Optional[str] = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> InvestigationPage:
    filters = [Investigation.workspace_id == workspace.id]
    if product_id:
        filters.append(Investigation.product_id == product_id)
    if search:
        filters.append(Investigation.question.icontains(search, autoescape=True))
    total = db.scalar(select(func.count()).select_from(Investigation).where(*filters)) or 0
    items = db.scalars(
        select(Investigation).where(*filters).order_by(Investigation.created_at.desc(), Investigation.id).limit(limit).offset(offset)
    ).all()
    return InvestigationPage(items=[InvestigationSummary.model_validate(item) for item in items], total=total, limit=limit, offset=offset)


@router.get("/{investigation_id}", response_model=InvestigationRunResponse)
def get_investigation(
    investigation_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> dict:
    record = get_owned(db, workspace, investigation_id)
    return {**record.result, "rating": record.rating, "note": record.note}


@router.patch("/{investigation_id}", response_model=InvestigationSummary)
def review_investigation(
    investigation_id: str,
    payload: InvestigationFeedback,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> Investigation:
    record = get_owned(db, workspace, investigation_id)
    for name, value in payload.model_dump(exclude_unset=True).items():
        setattr(record, name, value)
    db.commit()
    db.refresh(record)
    return record


@router.delete("/{investigation_id}", status_code=204)
def delete_investigation(
    investigation_id: str,
    workspace: Workspace = Depends(require_workspace_editor),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    record = get_owned(db, workspace, investigation_id)
    db.query(InvestigationCheckpoint).filter_by(investigation_id=record.id).delete()
    db.delete(record)
    record_audit(db, workspace.id, user.id, "investigation.delete", {"investigation_id": investigation_id})
    db.commit()


@router.get("/{investigation_id}/checkpoints")
def get_checkpoints(
    investigation_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[dict]:
    record = get_owned(db, workspace, investigation_id)
    return [
        {"sequence": item.sequence, "node": item.node, "status": item.status, "detail": item.detail,
         "duration_ms": item.duration_ms, "state": item.state}
        for item in db.scalars(
            select(InvestigationCheckpoint).where(InvestigationCheckpoint.investigation_id == record.id)
            .order_by(InvestigationCheckpoint.sequence))
    ]


@router.post("/{investigation_id}/rerun", response_model=InvestigationRunResponse,
             dependencies=[Depends(rate_limit("investigate", 30))])
def rerun_investigation(
    investigation_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvestigationRunResponse:
    """Repeat the stored plan on current data, without interpreting the question again."""
    record = get_owned(db, workspace, investigation_id)
    began = time.perf_counter()
    stored = record.result.get("interpretation")
    if stored is None:
        raise HTTPException(status_code=409, detail="This investigation has no stored plan to run again")
    catalog = load_catalog(db, workspace, record.product_id)
    try:
        intent = validate_intent(
            InvestigationQuestionIntent.model_validate(stored).model_dump_json(), features=catalog.features,
            releases=catalog.releases, allowed_event_names=catalog.event_names, experiments=catalog.experiments,
        )
    except InvalidQuestionInterpretation as exc:
        raise HTTPException(status_code=409, detail="The stored plan refers to data that no longer exists") from exc
    return execute(
        db, workspace=workspace, user=user, catalog=catalog, question=record.question, intent=intent,
        interpreter=record.interpreter, interpret_ms=0.0, began=began,
    )


@router.post("/evidence", deprecated=True)
def investigate(
    product_id: str,
    question: str,
    feature_key: Optional[str] = None,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> dict:
    product = db.scalar(select(Product).where(Product.id == product_id, Product.workspace_id == workspace.id))
    if product is None:
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")
    end = end_at or datetime.now(timezone.utc)
    start = start_at or end - timedelta(days=30)
    feedback_filters = [
        FeedbackRecord.workspace_id == workspace.id,
        FeedbackRecord.product_id == product_id,
        FeedbackRecord.submitted_at >= start,
        FeedbackRecord.submitted_at <= end,
    ]
    if feature_key:
        feedback_filters.append(FeedbackRecord.feature_key == feature_key)
    feedback_total = db.scalar(select(func.count()).select_from(FeedbackRecord).where(*feedback_filters)) or 0
    negative_count = db.scalar(
        select(func.count()).select_from(FeedbackRecord).where(*feedback_filters, FeedbackRecord.sentiment == "negative")
    ) or 0
    releases = list(db.scalars(
        select(Release)
        .where(
            Release.workspace_id == workspace.id,
            Release.product_id == product_id,
            Release.released_at >= start,
            Release.released_at <= end,
        )
        .order_by(Release.released_at.desc())
        .limit(10)
    ).all())
    funnel = None
    if feature_key in ("checkout", "payment", None):
        counts = sequential_funnel_counts(
            db,
            workspace_id=workspace.id,
            steps=["app_opened", "checkout_started", "payment_completed"],
            start_at=start,
            end_at=end,
            product_id=product_id,
        )
        funnel = {
            "entered_users": counts[0],
            "converted_users": counts[-1],
            "conversion_rate": counts[-1] / counts[0] if counts[0] else None,
        }
    evidence = []
    for release in releases:
        evidence.append({
            "source": "release",
            "reference_id": release.id,
            "finding": f"{release.name} ({release.version}) was recorded at {release.released_at.isoformat()}",
            "strength": "temporal_association",
        })
    evidence.append({
        "source": "feedback",
        "reference_id": None,
        "finding": f"{negative_count} negative feedback records among {feedback_total} records",
        "strength": "descriptive",
    })
    if funnel:
        evidence.append({
            "source": "events",
            "reference_id": None,
            "finding": f"{funnel['converted_users']} of {funnel['entered_users']} users completed the checkout/payment sequence",
            "strength": "descriptive",
        })
    limitations = [
        "Cross-module comparisons are observational unless backed by a completed randomized experiment.",
        "No result establishes causality without statistical and design evidence.",
    ]
    return {
        "question": question,
        "feature_key": feature_key,
        "period": {"start_at": start, "end_at": end},
        "evidence": evidence,
        "recommendations": [
            "Review mapped releases and PRs associated with the selected feature.",
            "Validate unusual feedback or event changes using the experiment and statistical modules.",
        ] if evidence else ["Collect more data before prioritizing a product action."],
        "limitations": limitations,
    }
