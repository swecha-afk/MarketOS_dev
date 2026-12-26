from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_workspace
from app.models import Product, ProductEvent, Workspace
from app.schemas import (
    AnomalyAnalysis,
    AnomalyPoint,
    AnomalyRequest,
    CohortAnalysis,
    CohortRequest,
    FunnelRequest,
    FunnelResult,
    FunnelSegmentResult,
    FunnelStepResult,
    FunnelTrendPoint,
    FunnelTrendResult,
    SegmentAnalysis,
    SegmentRequest,
    ObservedAnomaly,
    TrendRequest,
)
from app.services.anomaly_detection import detect_rolling_anomalies
from app.services.cohort_analytics import (
    first_activity_cohorts,
    first_purchase_cohorts,
    registration_cohorts,
)
from app.services.funnel_analytics import (
    daily_sequential_funnel_counts,
    funnel_counts_by_segment,
    sequential_funnel_counts,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def make_step_results(names: list[str], counts: list[int]) -> list[FunnelStepResult]:
    result_steps = []
    for index, (event_name, users) in enumerate(zip(names, counts)):
        if index == 0:
            conversion = None
            dropoff_users = None
            dropoff_rate = None
        else:
            previous_users = counts[index - 1]
            conversion = users / previous_users if previous_users else 0.0
            dropoff_users = previous_users - users
            dropoff_rate = dropoff_users / previous_users if previous_users else 0.0
        result_steps.append(
            FunnelStepResult(
                event_name=event_name,
                users=users,
                conversion_from_previous=conversion,
                dropoff_users=dropoff_users,
                dropoff_rate=dropoff_rate,
            )
        )
    return result_steps


def ensure_product_access(payload: FunnelRequest, workspace: Workspace, db: Session) -> None:
    if payload.product_id and not db.scalar(
        select(Product.id).where(
            Product.id == payload.product_id,
            Product.workspace_id == workspace.id,
        )
    ):
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")


@router.post("/funnel", response_model=FunnelResult)
def analyze_funnel(
    payload: FunnelRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> FunnelResult:
    ensure_product_access(payload, workspace, db)

    counts = sequential_funnel_counts(
        db,
        workspace_id=workspace.id,
        steps=payload.steps,
        start_at=payload.start_at,
        end_at=payload.end_at,
        product_id=payload.product_id,
    )
    entered = counts[0]
    converted = counts[-1]
    return FunnelResult(
        start_at=payload.start_at,
        end_at=payload.end_at,
        product_id=payload.product_id,
        steps=make_step_results(payload.steps, counts),
        entered_users=entered,
        converted_users=converted,
        overall_conversion_rate=converted / entered if entered else 0.0,
    )


@router.post("/trends", response_model=FunnelTrendResult)
def analyze_funnel_trends(
    payload: TrendRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> FunnelTrendResult:
    ensure_product_access(payload, workspace, db)
    points = []
    current_day = payload.start_at.date()
    last_day = payload.end_at.date()
    while current_day <= last_day:
        day_start = datetime.combine(current_day, time.min, timezone.utc)
        day_end = day_start + timedelta(days=1, microseconds=-1)
        day_start = max(day_start, payload.start_at)
        day_end = min(day_end, payload.end_at)
        counts = sequential_funnel_counts(
            db,
            workspace_id=workspace.id,
            steps=payload.steps,
            start_at=day_start,
            end_at=day_end,
            product_id=payload.product_id,
        )
        entered = counts[0]
        converted = counts[-1]
        points.append(
            FunnelTrendPoint(
                day=datetime.combine(current_day, time.min, timezone.utc),
                entered_users=entered,
                converted_users=converted,
                conversion_rate=converted / entered if entered else 0.0,
            )
        )
        current_day += timedelta(days=1)

    return FunnelTrendResult(
        start_at=payload.start_at,
        end_at=payload.end_at,
        steps=payload.steps,
        points=points,
        interpretation=(
            "Each point groups entrants by UTC calendar day and counts users who complete "
            "the configured event sequence later on that same day."
        ),
    )


@router.post("/segments", response_model=SegmentAnalysis)
def analyze_segments(
    payload: SegmentRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> SegmentAnalysis:
    ensure_product_access(payload, workspace, db)
    try:
        segment_counts = funnel_counts_by_segment(
            db,
            workspace_id=workspace.id,
            dimension=payload.dimension,
            steps=payload.steps,
            start_at=payload.start_at,
            end_at=payload.end_at,
            product_id=payload.product_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    segments = []
    for value, counts in segment_counts:
        entered = counts[0]
        converted = counts[-1]
        segments.append(
            FunnelSegmentResult(
                segment=value if value is not None else "Unknown",
                entered_users=entered,
                converted_users=converted,
                overall_conversion_rate=converted / entered if entered else 0.0,
                steps=make_step_results(payload.steps, counts),
            )
        )
    return SegmentAnalysis(
        dimension=payload.dimension,
        start_at=payload.start_at,
        end_at=payload.end_at,
        product_id=payload.product_id,
        segments=segments,
    )


@router.post("/cohorts", response_model=CohortAnalysis)
def analyze_cohorts(
    payload: CohortRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> CohortAnalysis:
    ensure_product_access(payload, workspace, db)
    cohort_service = {
        "first_activity": first_activity_cohorts,
        "registration": registration_cohorts,
        "first_purchase": first_purchase_cohorts,
    }[payload.cohort_definition]
    cohort_names = {
        "first_activity": "first_product_activity_week",
        "registration": "registration_week",
        "first_purchase": "first_purchase_week",
    }
    cohorts = cohort_service(
        db,
        workspace_id=workspace.id,
        start_at=payload.start_at,
        end_at=payload.end_at,
        product_id=payload.product_id,
        cohort_periods=payload.cohort_periods,
    )
    return CohortAnalysis(
        cohort_definition=cohort_names[payload.cohort_definition],
        start_at=payload.start_at,
        end_at=payload.end_at,
        product_id=payload.product_id,
        cohorts=cohorts,
    )


@router.post("/anomalies", response_model=AnomalyAnalysis)
def analyze_anomalies(
    payload: AnomalyRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> AnomalyAnalysis:
    ensure_product_access(payload, workspace, db)
    detection_start = payload.start_at.date()
    detection_end = payload.end_at.date()
    baseline_start = detection_start - timedelta(days=payload.rolling_window_days)
    if payload.metric == "funnel_conversion":
        daily_rows = daily_sequential_funnel_counts(
            db,
            workspace_id=workspace.id,
            steps=payload.steps or [],
            start_at=datetime.combine(baseline_start, time.min, timezone.utc),
            end_at=payload.end_at,
            product_id=payload.product_id,
        )
        daily_values = {
            day: converted / entered if entered else None
            for day, entered, converted in daily_rows
        }
    else:
        day_column = func.date(ProductEvent.event_timestamp).label("day")
        actor_type = case(
            (ProductEvent.user_id.is_not(None), literal("user")),
            else_=literal("anonymous"),
        )
        actor_id = case(
            (ProductEvent.user_id.is_not(None), ProductEvent.user_id),
            else_=ProductEvent.anonymous_id,
        )
        metric_expression = (
            func.count(ProductEvent.id)
            if payload.metric == "event_count"
            else func.count(func.distinct(actor_type.concat(":").concat(actor_id)))
        )
        filters = [
            ProductEvent.workspace_id == workspace.id,
            ProductEvent.event_name == payload.event_name,
            ProductEvent.event_timestamp >= datetime.combine(baseline_start, time.min, timezone.utc),
            ProductEvent.event_timestamp <= payload.end_at,
        ]
        if payload.product_id:
            filters.append(ProductEvent.product_id == payload.product_id)

        daily_rows = db.execute(
            select(day_column, metric_expression.label("value"))
            .where(*filters)
            .group_by(day_column)
            .order_by(day_column)
        ).all()
        daily_values = {
            row.day if isinstance(row.day, date) else date.fromisoformat(row.day): float(row.value)
            for row in daily_rows
        }
    days = []
    values: list[Optional[float]] = []
    current_day = baseline_start
    while current_day <= detection_end:
        days.append(current_day)
        values.append(
            daily_values.get(current_day)
            if payload.metric == "funnel_conversion"
            else daily_values.get(current_day, 0.0)
        )
        current_day += timedelta(days=1)

    point_data, anomaly_data = detect_rolling_anomalies(
        days=days,
        values=values,
        detection_start=detection_start,
        rolling_window_days=payload.rolling_window_days,
        minimum_baseline_periods=payload.minimum_baseline_periods,
        z_threshold=payload.z_threshold,
    )
    return AnomalyAnalysis(
        event_name=payload.event_name or "funnel_conversion",
        metric=payload.metric,
        steps=payload.steps,
        start_at=payload.start_at,
        end_at=payload.end_at,
        rolling_window_days=payload.rolling_window_days,
        z_threshold=payload.z_threshold,
        points=[
            AnomalyPoint(
                day=datetime.combine(point["day"], time.min, timezone.utc),
                value=point["value"],
                baseline_mean=point["baseline_mean"],
                is_anomaly=point["is_anomaly"],
            )
            for point in point_data
            if point["day"] >= detection_start
        ],
        anomalies=[
            ObservedAnomaly(
                day=datetime.combine(anomaly["day"], time.min, timezone.utc),
                observed_value=anomaly["observed_value"],
                baseline_mean=anomaly["baseline_mean"],
                baseline_stddev=anomaly["baseline_stddev"],
                z_score=anomaly["z_score"],
                direction=anomaly["direction"],
            )
            for anomaly in anomaly_data
        ],
        interpretation=(
            (
                "Daily rates count distinct users completing the configured event sequence "
                "on the same UTC day. "
            )
            if payload.metric == "funnel_conversion"
            else ""
        )
        + (
            "These are statistical deviations from a rolling baseline. "
            "They indicate observed anomalies, not confirmed product issues or causes."
        ),
    )
