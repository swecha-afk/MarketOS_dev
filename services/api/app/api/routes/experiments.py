from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.database import get_db
from app.deps import get_current_workspace, require_workspace_editor
from app.models import Experiment, ExperimentStatus, Product, Workspace
from app.schemas import (
    ExperimentAnalysis,
    ExperimentAnalysisRequest,
    ExperimentArmOutcomeRead,
    ExperimentCreate,
    ExperimentOutcomesFromEvents,
    ExperimentOutcomesWrite,
    ExperimentRead,
    ExperimentReport,
)
from app.services.experiment_analysis import build_experiment_report, outcomes_from_events, stored_outcomes, upsert_outcomes
from app.services.statistical_analysis import two_proportion_comparison

router = APIRouter(prefix="/experiments", tags=["experiments"])


def ensure_product(product_id: str, workspace: Workspace, db: Session) -> Product:
    product = db.scalar(select(Product).where(Product.id == product_id, Product.workspace_id == workspace.id))
    if product is None:
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")
    return product


def get_owned(experiment_id: str, workspace: Workspace, db: Session) -> Experiment:
    experiment = db.get(Experiment, experiment_id)
    if experiment is None or experiment.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Experiment is unavailable")
    return experiment


@router.post("", response_model=ExperimentRead, status_code=201)
def create_experiment(
    product_id: str,
    payload: ExperimentCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> Experiment:
    ensure_product(product_id, workspace, db)
    experiment = Experiment(
        workspace_id=workspace.id,
        product_id=product_id,
        experiment_key=payload.experiment_key,
        name=payload.name,
        hypothesis=payload.hypothesis,
        description=payload.description,
        start_at=payload.start_at,
        end_at=payload.end_at,
        control_group=payload.control_group,
        treatment_groups=payload.treatment_groups,
        primary_metric=payload.primary_metric,
        secondary_metrics=payload.secondary_metrics,
        assignment=payload.assignment,
        status=ExperimentStatus(payload.status),
    )
    db.add(experiment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Experiment key already exists") from exc
    db.refresh(experiment)
    return experiment


@router.get("", response_model=list[ExperimentRead])
def list_experiments(
    product_id: str,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[Experiment]:
    ensure_product(product_id, workspace, db)
    filters = [Experiment.workspace_id == workspace.id, Experiment.product_id == product_id]
    if status_filter:
        try:
            filters.append(Experiment.status == ExperimentStatus(status_filter))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid experiment status") from exc
    return list(db.scalars(select(Experiment).where(*filters).order_by(Experiment.start_at.desc(), Experiment.id)).all())


@router.get("/{experiment_id}", response_model=ExperimentRead)
def get_experiment(
    experiment_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> Experiment:
    return get_owned(experiment_id, workspace, db)


@router.post("/{experiment_id}/analysis", response_model=ExperimentAnalysis)
def analyze_experiment(
    experiment_id: str,
    payload: ExperimentAnalysisRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> ExperimentAnalysis:
    experiment = get_owned(experiment_id, workspace, db)
    result = two_proportion_comparison(
        control_count=payload.control_count,
        control_conversions=payload.control_conversions,
        treatment_count=payload.treatment_count,
        treatment_conversions=payload.treatment_conversions,
    )
    return ExperimentAnalysis(experiment_id=experiment.id, **result)


@router.put("/{experiment_id}/outcomes", response_model=list[ExperimentArmOutcomeRead])
def record_outcomes(
    experiment_id: str,
    payload: ExperimentOutcomesWrite,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
):
    experiment = get_owned(experiment_id, workspace, db)
    return save_outcomes(
        db, experiment, metric=payload.metric or experiment.primary_metric, source="manual", is_synthetic=payload.is_synthetic,
        arms=[(item.arm, item.participants, item.conversions) for item in payload.arms],
    )


@router.post("/{experiment_id}/outcomes/from-events", response_model=list[ExperimentArmOutcomeRead])
def compute_outcomes(
    experiment_id: str,
    payload: ExperimentOutcomesFromEvents,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
):
    experiment = get_owned(experiment_id, workspace, db)
    arms = outcomes_from_events(db, experiment, exposure_event=payload.exposure_event, conversion_event=payload.conversion_event)
    if not arms:
        raise HTTPException(status_code=422, detail=(
            f"No {payload.exposure_event} events were found for this experiment. They need the properties "
            f"experiment_key = {experiment.experiment_key} and variant = the arm name."))
    return save_outcomes(db, experiment, metric=payload.metric or experiment.primary_metric, arms=arms, source="events", is_synthetic=False)


def save_outcomes(db: Session, experiment: Experiment, **values):
    try:
        outcomes = upsert_outcomes(db, experiment, **values)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record_audit(db, experiment.workspace_id, None, "experiment.outcomes", {"experiment_id": experiment.id, "source": values["source"]})
    db.commit()
    return outcomes


@router.get("/{experiment_id}/report", response_model=ExperimentReport)
def get_report(
    experiment_id: str,
    metric: Optional[str] = Query(default=None, max_length=100),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> dict:
    experiment = get_owned(experiment_id, workspace, db)
    try:
        return build_experiment_report(experiment, stored_outcomes(db, experiment, metric))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
