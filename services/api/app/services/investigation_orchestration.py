from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session

from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Experiment,
    FeedbackRecord,
    ProductEvent,
    ProductFeature,
    Release,
)
from app.schemas import (
    InvestigationEvidence,
    InvestigationQuestionIntent,
    InvestigationRunResponse,
    InvestigationStatisticalFinding,
    InvestigationTimeRange,
    InvestigationUserInput,
)
from app.services.anomaly_detection import detect_rolling_anomalies
from app.services.cohort_analytics import (
    first_activity_cohorts,
    first_purchase_cohorts,
    registration_cohorts,
    segment_retention,
)
from app.services.diagnostics import production_deployments
from app.services.experiment_analysis import build_experiment_report, stored_outcomes
from app.services.statistical_analysis import MINIMUM_SAMPLE, chi_square_test, two_proportion_comparison
from app.services.funnel_analytics import (
    funnel_counts_by_segment,
    sequential_funnel_counts,
)

MAX_INVESTIGATION_DAYS = 366
MAX_ANOMALY_DAYS = 31
REFERENCE_SAMPLE_LIMIT = 25
SEGMENT_DIMENSIONS = {
    "device",
    "operating_system",
    "app_version",
    "country",
    "user_type",
    "acquisition_channel",
}


def _clarification_response(
    *,
    product_id: str,
    question: str,
    intent: Optional[InvestigationQuestionIntent],
    period: Optional[InvestigationTimeRange],
    period_source: Optional[str],
    questions: Sequence[str],
) -> InvestigationRunResponse:
    return InvestigationRunResponse(
        status="clarification_required",
        user_input=InvestigationUserInput(product_id=product_id, question=question),
        interpretation=intent,
        period=period,
        period_source=period_source,
        clarification_questions=list(dict.fromkeys(questions)),
        hypothesis_evaluation="not_performed",
        limitations=[
            "No analytics were queried because the request needs clarification.",
            "Model-generated hypotheses are proposals, not findings.",
        ],
    )


def _selected_feature_keys(
    intent: InvestigationQuestionIntent,
    features: Sequence[ProductFeature],
) -> tuple[list[str], list[str]]:
    area_keys = {
        feature.key for feature in features if intent.product_area and feature.area == intent.product_area
    }
    if intent.product_area and not area_keys:
        return [], ["The selected product area has no registered features."]
    if intent.feature_keys and area_keys and not set(intent.feature_keys).issubset(area_keys):
        return [], ["The selected feature does not belong to the selected product area."]
    selected = set(intent.feature_keys) or area_keys
    return sorted(selected), []


def _validate_plan(
    intent: InvestigationQuestionIntent,
    *,
    allowed_event_names: set[str],
    selected_feature_keys: Sequence[str],
    period: InvestigationTimeRange,
) -> list[str]:
    questions = list(intent.missing_information) + list(intent.ambiguities)
    if not intent.metrics:
        questions.append("Which supported metric should be investigated?")
    if (period.end_at.date() - period.start_at.date()).days > MAX_INVESTIGATION_DAYS:
        questions.append("Please narrow the requested date range to one year or less.")
    if "experiment_uplift" in intent.metrics and not intent.experiment_keys:
        questions.append("Which registered experiment should be analysed?")
    event_metrics = {"event_count", "unique_users", "anomaly_activity"}
    funnel_metrics = {"funnel_conversion", "segment_conversion", "release_impact"}
    if event_metrics.intersection(intent.metrics) and not intent.event_names:
        questions.append("Which observed product event or events should be counted?")
    if funnel_metrics.intersection(intent.metrics) and len(intent.funnel_steps) < 2:
        questions.append("Which ordered, observed event steps define the funnel?")
    if intent.metrics and not set(intent.event_names).issubset(allowed_event_names):
        questions.append("One or more requested event names are not present in this product's event catalog.")
    if not set(intent.funnel_steps).issubset(allowed_event_names):
        questions.append("One or more funnel steps are not present in this product's event catalog.")
    if "anomaly_activity" in intent.metrics:
        if len(intent.event_names) != 1:
            questions.append("Select exactly one event for rolling anomaly analysis.")
        if (period.end_at.date() - period.start_at.date()).days > MAX_ANOMALY_DAYS:
            questions.append("Rolling anomaly analysis supports a detection window of at most 31 days.")
    if "segment_conversion" in intent.metrics and not intent.segments:
        questions.append("Which product-user segment should be compared?")
    if "cohort_retention" in intent.metrics and not intent.cohorts:
        questions.append("Which cohort definition should be used: first activity, registration, or first purchase?")
    if "release_impact" in intent.metrics and not intent.release_ids:
        questions.append("Which catalogued release should be compared before and after deployment?")
    if intent.segments:
        dimensions = [segment.dimension for segment in intent.segments]
        if len(set(dimensions)) != len(dimensions):
            questions.append("Each segment dimension can be used once. Which value should be kept?")
        if sum(segment.value is None for segment in intent.segments) > 1 and intent.metrics != ["cohort_retention"]:
            questions.append("Break results down by one dimension at a time so they remain attributable.")
        if any(segment.dimension not in SEGMENT_DIMENSIONS for segment in intent.segments):
            questions.append("One or more requested segment dimensions are unsupported.")
        if event_metrics.intersection(intent.metrics) and any(
            segment.value is None for segment in intent.segments
        ):
            questions.append("Specify a segment value for event counts, or request a funnel segment breakdown.")
    if "cohort_retention" in intent.metrics and intent.segments and set(intent.cohorts) != {"first_activity"}:
        questions.append("Retention by segment is available for first-activity cohorts only. Use that definition?")
    if "experiment_uplift" in intent.metrics and intent.segments:
        questions.append("Experiment outcomes are stored per arm, not per user segment. Remove the segment to continue.")
    if "release_impact" in intent.metrics and any(segment.value is None for segment in intent.segments):
        questions.append("Release comparisons need specific segment values, for example Android rather than all operating systems.")
    if "negative_feedback_volume" in intent.metrics and intent.segments:
        questions.append("Feedback records do not contain the requested typed segment dimensions.")
    if "release_impact" in intent.metrics and selected_feature_keys:
        questions.append("Release impact is currently calculated for the release's whole product, not a feature subset.")
    return list(dict.fromkeys(questions))


def _event_filters(
    *,
    workspace_id: str,
    product_id: str,
    start_at: datetime,
    end_at: datetime,
    feature_keys: Sequence[str],
    segments: Sequence[Any],
):
    filters = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.product_id == product_id,
        ProductEvent.event_timestamp >= start_at,
        ProductEvent.event_timestamp <= end_at,
    ]
    if feature_keys:
        filters.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    for segment in segments:
        column = getattr(ProductEvent, segment.dimension)
        filters.append(column.is_(None) if segment.value is None else column == segment.value)
    return filters


def _evidence(
    source: str,
    metric: str,
    label: str,
    value: dict[str, Any],
    reference_ids: Optional[list[str]] = None,
    definition: Optional[dict[str, Any]] = None,
) -> InvestigationEvidence:
    return InvestigationEvidence(
        definition=definition or {},
        source=source,
        metric=metric,
        label=label,
        value=value,
        reference_ids=reference_ids or [],
        status="observed" if _value_has_observations(source, value) else "insufficient_evidence",
    )


def _value_has_observations(source: str, value: dict[str, Any]) -> bool:
    if source == "events":
        if any(value.get(key, 0) for key in ("event_count", "unique_users", "entered_users", "groups_compared")):
            return True
        return any(point.get("value") not in (None, 0) for point in value.get("points", []))
    if source == "feedback":
        return bool(value.get("total_records", 0) or value.get("record_count", 0))
    if source == "cohorts":
        return bool(value.get("cohorts") or value.get("segments"))
    if source == "experiments":
        return bool(value.get("comparisons"))
    if source == "releases":
        return bool(value.get("before", {}).get("entered_users") or value.get("after", {}).get("entered_users"))
    return False


def _metric_has_observations(item: InvestigationEvidence) -> bool:
    return item.status == "observed"


def _run_event_metrics(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    intent: InvestigationQuestionIntent,
    feature_keys: Sequence[str],
    period: InvestigationTimeRange,
) -> list[InvestigationEvidence]:
    evidence = []
    for event_name in intent.event_names:
        filters = _event_filters(
            workspace_id=workspace_id,
            product_id=product_id,
            start_at=period.start_at,
            end_at=period.end_at,
            feature_keys=feature_keys,
            segments=intent.segments,
        )
        filters.append(ProductEvent.event_name == event_name)
        requested = []
        if "event_count" in intent.metrics:
            requested.append(func.count(ProductEvent.id).label("event_count"))
        if "unique_users" in intent.metrics:
            actor_key = case(
                (ProductEvent.user_id.is_not(None), literal("user:").concat(ProductEvent.user_id)),
                else_=literal("anonymous:").concat(ProductEvent.anonymous_id),
            )
            requested.append(func.count(func.distinct(actor_key)).label("unique_users"))
        if requested:
            result = db.execute(select(*requested).where(*filters)).one()._mapping
            references = db.scalars(
                select(ProductEvent.id)
                .where(*filters)
                .order_by(ProductEvent.event_timestamp, ProductEvent.id)
                .limit(REFERENCE_SAMPLE_LIMIT)
            ).all()
            evidence.append(
                _evidence(
                    "events",
                    ",".join(metric for metric in ("event_count", "unique_users") if metric in intent.metrics),
                    f"{event_name} events",
                    {
                        "event_name": event_name,
                        **{
                            metric: int(result[metric])
                            for metric in ("event_count", "unique_users")
                            if metric in intent.metrics
                        },
                        "period_start": period.start_at.isoformat(),
                        "period_end": period.end_at.isoformat(),
                    },
                    [f"product_event:{reference}" for reference in references],
                )
            )
    return evidence


def _run_feedback_metric(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    feature_keys: Sequence[str],
    period: InvestigationTimeRange,
) -> InvestigationEvidence:
    filters = [
        FeedbackRecord.workspace_id == workspace_id,
        FeedbackRecord.product_id == product_id,
        FeedbackRecord.submitted_at >= period.start_at,
        FeedbackRecord.submitted_at <= period.end_at,
    ]
    if feature_keys:
        filters.append(FeedbackRecord.feature_key.in_(feature_keys))
    total_records = int(
        db.scalar(select(func.count()).select_from(FeedbackRecord).where(*filters)) or 0
    )
    negative_filters = [*filters, FeedbackRecord.sentiment == "negative"]
    total = int(db.scalar(select(func.count()).select_from(FeedbackRecord).where(*negative_filters)) or 0)

    def breakdown(column) -> list[dict[str, Any]]:
        negative = func.sum(case((FeedbackRecord.sentiment == "negative", 1), else_=0))
        return [
            {"name": name or "unassigned", "negative": int(count or 0), "total": int(records)}
            for name, count, records in db.execute(
                select(column, negative, func.count()).where(*filters).group_by(column)
                .order_by(negative.desc(), column).limit(10)
            )
        ]

    references = db.scalars(
        select(FeedbackRecord.id)
        .where(*negative_filters)
        .order_by(FeedbackRecord.submitted_at, FeedbackRecord.id)
        .limit(REFERENCE_SAMPLE_LIMIT)
    ).all()
    return _evidence(
        "feedback",
        "negative_feedback_volume",
        "Negative feedback records",
        {
            "record_count": total,
            "total_records": total_records,
            "by_feature": breakdown(FeedbackRecord.feature_key),
            "by_topic": breakdown(FeedbackRecord.primary_topic),
            "period_start": period.start_at.isoformat(),
            "period_end": period.end_at.isoformat(),
        },
        [f"feedback_record:{reference}" for reference in references],
    )


def _run_funnel_metric(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    intent: InvestigationQuestionIntent,
    feature_keys: Sequence[str],
    period: InvestigationTimeRange,
) -> list[InvestigationEvidence]:
    evidence = []
    segment = next((item for item in intent.segments if item.value is None), None)
    entry_filters = {item.dimension: item.value for item in intent.segments if item.value is not None}
    if segment is not None:
        grouped = funnel_counts_by_segment(
            db,
            workspace_id=workspace_id,
            dimension=segment.dimension,
            steps=intent.funnel_steps,
            start_at=period.start_at,
            end_at=period.end_at,
            product_id=product_id,
            feature_keys=feature_keys,
            entry_filters=entry_filters,
        )
        if "funnel_conversion" in intent.metrics or "segment_conversion" in intent.metrics:
            for value, counts in grouped:
                entered = counts[0]
                converted = counts[-1]
                evidence.append(
                    _evidence(
                        "events",
                        "segment_conversion",
                        f"{segment.dimension}={value if value is not None else 'Unknown'}",
                        {
                            "dimension": segment.dimension,
                            "segment": value,
                            "steps": [
                                {"event_name": event_name, "users": count}
                                for event_name, count in zip(intent.funnel_steps, counts)
                            ],
                            "entered_users": entered,
                            "converted_users": converted,
                            "conversion_rate": converted / entered if entered else None,
                            "period_start": period.start_at.isoformat(),
                            "period_end": period.end_at.isoformat(),
                        },
                    )
                )
            sized = [item for item in evidence if item.value["entered_users"] >= MINIMUM_SAMPLE]
            if len(sized) >= 2:
                test = chi_square_test([(item.value["entered_users"], item.value["converted_users"]) for item in sized])
                evidence.append(_evidence(
                    "events", "segment_difference", "Test for any difference between the groups",
                    {**test, "groups_compared": len(sized), "minimum_group_size": MINIMUM_SAMPLE},
                ))
        return evidence

    counts = sequential_funnel_counts(
        db,
        workspace_id=workspace_id,
        steps=intent.funnel_steps,
        start_at=period.start_at,
        end_at=period.end_at,
        product_id=product_id,
        entry_filters=entry_filters,
        feature_keys=feature_keys,
    )
    entered, converted = counts[0], counts[-1]
    evidence.append(
        _evidence(
            "events",
            "funnel_conversion",
            "Configured sequential funnel",
            {
                "steps": [
                    {"event_name": event_name, "users": count}
                    for event_name, count in zip(intent.funnel_steps, counts)
                ],
                "entered_users": entered,
                "converted_users": converted,
                "conversion_rate": converted / entered if entered else None,
                "period_start": period.start_at.isoformat(),
                "period_end": period.end_at.isoformat(),
                "segment": entry_filters or None,
            },
        )
    )
    return evidence


def _run_cohort_metrics(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    intent: InvestigationQuestionIntent,
    feature_keys: Sequence[str],
    period: InvestigationTimeRange,
) -> list[InvestigationEvidence]:
    cohort_services = {
        "first_activity": first_activity_cohorts,
        "registration": registration_cohorts,
        "first_purchase": first_purchase_cohorts,
    }
    evidence = []
    if intent.segments:
        breakdowns = [item.dimension for item in intent.segments if item.value is None] or [None]
        filters = {item.dimension: item.value for item in intent.segments if item.value is not None}
        return [
            _evidence(
                "cohorts", "cohort_retention",
                f"14-day return rate by {breakdown.replace('_', ' ')}" if breakdown else "14-day return rate for the segment",
                segment_retention(
                    db, workspace_id=workspace_id, product_id=product_id, start_at=period.start_at, end_at=period.end_at,
                    dimension=breakdown, filters=filters, feature_keys=feature_keys,
                ),
                definition={"function": "segment_retention", "dimension": breakdown, "segment": filters or None,
                            "retained": "any event 1 to 14 days after the first ever event",
                            "earlier_vs_recent": "first half against second half of fully observed new users"},
            )
            for breakdown in breakdowns
        ]
    for definition in intent.cohorts:
        cohorts = cohort_services[definition](
            db,
            workspace_id=workspace_id,
            start_at=period.start_at,
            end_at=period.end_at,
            product_id=product_id,
            cohort_periods=intent.cohort_periods,
            feature_keys=feature_keys,
        )
        evidence.append(
            _evidence(
                "cohorts",
                "cohort_retention",
                f"{definition.replace('_', ' ').title()} cohort retention",
                {
                    "cohort_definition": definition,
                    "cohort_periods": intent.cohort_periods,
                    "cohorts": cohorts,
                    "period_start": period.start_at.isoformat(),
                    "period_end": period.end_at.isoformat(),
                },
            )
        )
    return evidence


def _run_anomaly_metric(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    event_name: str,
    feature_keys: Sequence[str],
    segments: Sequence[Any],
    period: InvestigationTimeRange,
) -> tuple[InvestigationEvidence, list[InvestigationStatisticalFinding]]:
    detection_start = period.start_at.date()
    detection_end = period.end_at.date()
    baseline_start = detection_start - timedelta(days=7)
    day_expression = (
        func.date(func.timezone("UTC", ProductEvent.event_timestamp))
        if db.get_bind().dialect.name == "postgresql"
        else func.date(ProductEvent.event_timestamp)
    )
    filters = _event_filters(
        workspace_id=workspace_id,
        product_id=product_id,
        start_at=datetime.combine(baseline_start, time.min, timezone.utc),
        end_at=period.end_at,
        feature_keys=feature_keys,
        segments=segments,
    )
    filters.append(ProductEvent.event_name == event_name)
    rows = db.execute(
        select(day_expression, func.count(ProductEvent.id))
        .where(*filters)
        .group_by(day_expression)
        .order_by(day_expression)
    ).all()
    daily = {
        row[0] if isinstance(row[0], date) else date.fromisoformat(row[0]): int(row[1])
        for row in rows
    }
    days = []
    values = []
    current_day = baseline_start
    while current_day <= detection_end:
        days.append(current_day)
        values.append(float(daily.get(current_day, 0)))
        current_day += timedelta(days=1)
    point_data, anomaly_data = detect_rolling_anomalies(
        days=days,
        values=values,
        detection_start=detection_start,
        rolling_window_days=7,
        minimum_baseline_periods=5,
        z_threshold=3.0,
    )
    points = [point for point in point_data if point["day"] >= detection_start]
    findings = [
        InvestigationStatisticalFinding(
            metric="anomaly_activity",
            event_name=event_name,
            day=datetime.combine(item["day"], time.min, timezone.utc),
            observed_value=item["observed_value"],
            baseline_mean=item["baseline_mean"],
            baseline_stddev=item["baseline_stddev"],
            z_score=item["z_score"],
            direction=item["direction"],
        )
        for item in anomaly_data
    ]
    nearby = [
        {"version": release.version, "release_name": release.name, "deployed_at": deployment.deployed_at.isoformat(),
         "anomaly_day": item["day"].isoformat(), "deployment_id": deployment.id}
        for item in anomaly_data[:10]
        for deployment, release in production_deployments(
            db, workspace_id=workspace_id, product_id=product_id,
            start_at=datetime.combine(item["day"], time.min, timezone.utc) - timedelta(days=2),
            end_at=datetime.combine(item["day"], time.max, timezone.utc),
        )
    ]
    return (
        _evidence(
            "events",
            "anomaly_activity",
            f"Daily {event_name.replace('_', ' ')} events against the recent average",
            {
                "event_name": event_name,
                "points": points,
                "anomaly_count": len(findings),
                "rolling_window_days": 7,
                "z_threshold": 3.0,
                "deployments_within_two_days_before": nearby,
            },
            [f"deployment:{item['deployment_id']}" for item in nearby],
        ),
        findings,
    )


def _run_release_impact(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    intent: InvestigationQuestionIntent,
    feature_keys: Sequence[str],
    period: InvestigationTimeRange,
    period_source: str,
) -> tuple[list[InvestigationEvidence], list[str]]:
    evidence = []
    clarifications = []
    requested_window_days = (
        max(1, (period.end_at.date() - period.start_at.date()).days)
        if period_source == "model_interpreted"
        else 14
    )
    window_days = requested_window_days
    entry_filters = {item.dimension: item.value for item in intent.segments if item.value is not None}
    if window_days > 90:
        return [], ["Release comparisons are limited to 90 days on each side."]
    for release_id in intent.release_ids:
        release = db.scalar(
            select(Release).where(
                Release.id == release_id,
                Release.workspace_id == workspace_id,
                Release.product_id == product_id,
            )
        )
        if release is None:
            clarifications.append("A selected release is unavailable for this product.")
            continue
        deployment = db.scalar(
            select(Deployment)
            .where(
                Deployment.release_id == release.id,
                Deployment.environment == DeploymentEnvironment.production,
                Deployment.status.in_([DeploymentStatus.succeeded, DeploymentStatus.in_progress]),
            )
            .order_by(Deployment.deployed_at.desc())
            .limit(1)
        )
        if deployment is None:
            deployment = db.scalar(
                select(Deployment)
                .where(Deployment.release_id == release.id)
                .order_by(Deployment.deployed_at.desc())
                .limit(1)
            )
        if deployment is None:
            clarifications.append(f"Release {release.name} has no deployment timestamp to compare.")
            continue
        deployed_at = deployment.deployed_at
        if deployed_at.tzinfo is None:
            deployed_at = deployed_at.replace(tzinfo=timezone.utc)
        if period_source == "model_interpreted":
            if not period.start_at < deployed_at < period.end_at:
                clarifications.append(
                    f"The selected date range must include the deployment of {release.name}."
                )
                continue
            before_start = period.start_at
            after_end = period.end_at
        else:
            before_start = deployed_at - timedelta(days=window_days)
            after_end = min(deployed_at + timedelta(days=window_days), datetime.now(timezone.utc))
        before_counts = sequential_funnel_counts(
            db,
            workspace_id=workspace_id,
            steps=intent.funnel_steps,
            start_at=before_start,
            end_at=deployed_at,
            product_id=product_id,
            feature_keys=feature_keys,
            entry_filters=entry_filters,
        )
        after_counts = sequential_funnel_counts(
            db,
            workspace_id=workspace_id,
            steps=intent.funnel_steps,
            start_at=deployed_at,
            end_at=after_end,
            product_id=product_id,
            feature_keys=feature_keys,
            entry_filters=entry_filters,
        )
        before_entered, before_converted = before_counts[0], before_counts[-1]
        after_entered, after_converted = after_counts[0], after_counts[-1]
        before_rate = before_converted / before_entered if before_entered else None
        after_rate = after_converted / after_entered if after_entered else None
        comparison = None
        if before_entered and after_entered:
            tested = two_proportion_comparison(
                control_count=before_entered, control_conversions=before_converted,
                treatment_count=after_entered, treatment_conversions=after_converted,
            )
            comparison = {
                key: tested[key]
                for key in ("absolute_uplift", "relative_uplift", "confidence_interval_95", "p_value",
                            "statistically_significant", "sample_size_adequacy")
            }
        evidence.append(
            _evidence(
                "releases",
                "release_impact",
                f"Before/after funnel around {release.name} ({release.version})",
                {
                    "release_id": release.id,
                    "release_name": release.name,
                    "version": release.version,
                    "deployment_id": deployment.id,
                    "deployed_at": deployed_at.isoformat(),
                    "segment": entry_filters or None,
                    "comparison": comparison,
                    "before": {
                        "start_at": before_start.isoformat(),
                        "end_at": deployed_at.isoformat(),
                        "entered_users": before_entered,
                        "converted_users": before_converted,
                        "conversion_rate": before_rate,
                    },
                    "after": {
                        "start_at": deployed_at.isoformat(),
                        "end_at": after_end.isoformat(),
                        "entered_users": after_entered,
                        "converted_users": after_converted,
                        "conversion_rate": after_rate,
                    },
                    "interpretation": "Temporal association only; this comparison does not establish causality.",
                },
                [f"release:{release.id}", f"deployment:{deployment.id}"],
            )
        )
    return evidence, clarifications


def _run_experiment_metric(
    db: Session, *, workspace_id: str, product_id: str, experiment_keys: Sequence[str]
) -> tuple[list[InvestigationEvidence], list[str]]:
    evidence, clarifications = [], []
    for key in experiment_keys:
        experiment = db.scalar(select(Experiment).where(
            Experiment.workspace_id == workspace_id, Experiment.product_id == product_id, Experiment.experiment_key == key))
        if experiment is None:
            clarifications.append("The selected experiment is unavailable for this product.")
            continue
        outcomes = stored_outcomes(db, experiment)
        try:
            report = build_experiment_report(experiment, outcomes)
        except ValueError as exc:
            clarifications.append(f"{experiment.name}: {exc} Record its outcomes on the Experiments page, then ask again.")
            continue
        evidence.append(_evidence(
            "experiments", "experiment_uplift", f"{experiment.name} on {report['metric'].replace('_', ' ')}", report,
            [f"experiment:{experiment.id}"],
            {"function": "stored arm outcomes, two-proportion or Fisher exact test", "experiment_key": key,
             "metric": report["metric"], "correction": report["correction"]},
        ))
    return evidence, clarifications


def run_parameterized_investigation(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    question: str,
    intent: InvestigationQuestionIntent,
    features: Sequence[ProductFeature],
    allowed_event_names: set[str],
    diagnostic: bool = False,
) -> InvestigationRunResponse:
    """Validate the plan and run the descriptive metrics.

    With diagnostic=True the funnel and release comparison are left to the diagnostic stage,
    which computes them over one shared population.
    """
    now = datetime.now(timezone.utc)
    period_source = "model_interpreted" if intent.time_range else "default_last_30_days"
    period = intent.time_range or InvestigationTimeRange(
        start_at=now - timedelta(days=30),
        end_at=now,
    )
    user_input = InvestigationUserInput(product_id=product_id, question=question)
    feature_keys, feature_questions = _selected_feature_keys(intent, features)
    questions = feature_questions + _validate_plan(
        intent,
        allowed_event_names=allowed_event_names,
        selected_feature_keys=feature_keys,
        period=period,
    )
    if questions:
        return _clarification_response(
            product_id=product_id,
            question=question,
            intent=intent,
            period=period,
            period_source=period_source,
            questions=questions,
        )

    evidence = []
    statistical_findings = []
    if {"event_count", "unique_users"}.intersection(intent.metrics):
        evidence.extend(
            _run_event_metrics(
                db,
                workspace_id=workspace_id,
                product_id=product_id,
                intent=intent,
                feature_keys=feature_keys,
                period=period,
            )
        )
    if "negative_feedback_volume" in intent.metrics:
        evidence.append(
            _run_feedback_metric(
                db,
                workspace_id=workspace_id,
                product_id=product_id,
                feature_keys=feature_keys,
                period=period,
            )
        )
    if "experiment_uplift" in intent.metrics:
        experiment_evidence, experiment_questions = _run_experiment_metric(
            db, workspace_id=workspace_id, product_id=product_id, experiment_keys=intent.experiment_keys)
        evidence.extend(experiment_evidence)
        if experiment_questions:
            return _clarification_response(
                product_id=product_id, question=question, intent=intent, period=period,
                period_source=period_source, questions=experiment_questions)
    if not diagnostic and {"funnel_conversion", "segment_conversion"}.intersection(intent.metrics):
        evidence.extend(
            _run_funnel_metric(
                db,
                workspace_id=workspace_id,
                product_id=product_id,
                intent=intent,
                feature_keys=feature_keys,
                period=period,
            )
        )
    if "cohort_retention" in intent.metrics:
        evidence.extend(
            _run_cohort_metrics(
                db,
                workspace_id=workspace_id,
                product_id=product_id,
                intent=intent,
                feature_keys=feature_keys,
                period=period,
            )
        )
    if "anomaly_activity" in intent.metrics:
        anomaly_evidence, findings = _run_anomaly_metric(
            db,
            workspace_id=workspace_id,
            product_id=product_id,
            event_name=intent.event_names[0],
            feature_keys=feature_keys,
            segments=intent.segments,
            period=period,
        )
        evidence.append(anomaly_evidence)
        statistical_findings.extend(findings)
    if not diagnostic and "release_impact" in intent.metrics:
        release_evidence, release_questions = _run_release_impact(
            db,
            workspace_id=workspace_id,
            product_id=product_id,
            intent=intent,
            feature_keys=feature_keys,
            period=period,
            period_source=period_source,
        )
        evidence.extend(release_evidence)
        if release_questions:
            return _clarification_response(
                product_id=product_id,
                question=question,
                intent=intent,
                period=period,
                period_source=period_source,
                questions=release_questions,
            )

    limitations = [
        "This answer describes what was recorded; no causal conclusions are drawn from it.",
        "An unusual day is a statistical observation, not a confirmed problem or cause.",
        "Totals cover many records, so not every contributing record is listed.",
    ]
    for index, item in enumerate(evidence, start=1):
        item.id = f"E{index}"
        item.definition = {
            "function": item.metric, "from": period.start_at.isoformat(), "to": period.end_at.isoformat(),
            "feature_keys": feature_keys or None, **item.definition,
        }
    has_observations = any(_metric_has_observations(item) for item in evidence) or bool(statistical_findings)
    return InvestigationRunResponse(
        status="completed" if has_observations else "insufficient_evidence",
        user_input=user_input,
        interpretation=intent,
        period=period,
        period_source=period_source,
        evidence=evidence,
        statistical_findings=statistical_findings,
        hypothesis_evaluation="not_performed",
        limitations=limitations,
    )
