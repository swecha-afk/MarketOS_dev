"""Product health at a glance, plus automatic checks that point to something worth investigating."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import FeedbackRecord, ProductEvent
from app.services.anomaly_detection import detect_rolling_anomalies
from app.services.diagnostics import as_utc, collect_diagnostics, production_deployments, segment_label, step_label
from app.services.funnel_analytics import sequential_funnel_counts
from app.services.hypothesis_evaluation import pct, sentence
from app.services.local_interpreter import FUNNELS
from app.services.statistical_analysis import two_proportion_comparison

COMPARE_DAYS = 7
SERIES_DAYS = 30
CHECK_WINDOW_DAYS = 14


def build_overview(db: Session, *, workspace_id: str, product_id: str, now: Optional[datetime] = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    scope = [ProductEvent.workspace_id == workspace_id, ProductEvent.product_id == product_id]
    names = set(db.scalars(select(ProductEvent.event_name).where(*scope).distinct()))
    if not names:
        return {"has_data": False, "metrics": [], "daily": [], "deployments": [], "findings": [], "questions": []}

    recent, previous = (now - timedelta(days=COMPARE_DAYS), now), (now - timedelta(days=2 * COMPARE_DAYS), now - timedelta(days=COMPARE_DAYS))
    actor = func.coalesce(ProductEvent.user_id, ProductEvent.anonymous_id)

    def active(window: tuple[datetime, datetime]) -> int:
        return db.scalar(select(func.count(func.distinct(actor))).where(
            *scope, ProductEvent.event_timestamp >= window[0], ProductEvent.event_timestamp < window[1])) or 0

    metrics: list[dict[str, Any]] = []

    def add(key: str, label: str, kind: str, good: str, now_value: Any, before_value: Any, detail: str, significant: Optional[bool] = None) -> None:
        metrics.append({"key": key, "label": label, "kind": kind, "good": good, "value": now_value, "previous": before_value,
                        "detail": detail, "significant": significant})

    current_users = active(recent)
    add("active_users", "Active users", "count", "up", current_users, active(previous), "Different users with any event")

    def rate(key: str, label: str, good: str, funnel: str) -> None:
        steps = [step for step in FUNNELS[funnel] if step in names]
        if len(steps) < 2 or steps[-1] != FUNNELS[funnel][-1] or steps[0] != FUNNELS[funnel][0]:
            return
        cells = []
        for window in (previous, recent):
            counts = sequential_funnel_counts(
                db, workspace_id=workspace_id, product_id=product_id, steps=steps, start_at=window[0], end_at=window[1] - timedelta(microseconds=1))
            cells.append((counts[0], counts[-1]))
        (n0, c0), (n1, c1) = cells
        tested = two_proportion_comparison(control_count=n0, control_conversions=c0, treatment_count=n1, treatment_conversions=c1) if n0 and n1 else None
        add(key, label, "rate", good, c1 / n1 if n1 else None, c0 / n0 if n0 else None,
            f"{c1:,} of {n1:,} users", tested["statistically_significant"] if tested else None)

    rate("checkout_conversion", "Checkout conversion", "up", "checkout")
    rate("payment_failure_rate", "Payment failure rate", "down", "payment_failure")

    voice = [FeedbackRecord.workspace_id == workspace_id, FeedbackRecord.product_id == product_id]

    def negative(window: tuple[datetime, datetime]) -> tuple[int, int]:
        row = db.execute(select(func.count(FeedbackRecord.id), func.sum(case((FeedbackRecord.sentiment == "negative", 1), else_=0))).where(
            *voice, FeedbackRecord.submitted_at >= window[0], FeedbackRecord.submitted_at < window[1])).one()
        return int(row[0]), int(row[1] or 0)

    (total, bad), (_, bad_before) = negative(recent), negative(previous)
    add("negative_feedback", "Negative feedback", "count", "down", bad, bad_before, f"of {total:,} records")

    daily = _daily(db, scope, names, now)
    deployments = [
        {"release_id": release.id, "name": release.name, "version": release.version, "deployed_at": as_utc(deployment.deployed_at).isoformat()}
        for deployment, release in production_deployments(
            db, workspace_id=workspace_id, product_id=product_id, start_at=now - timedelta(days=SERIES_DAYS), end_at=now)
    ]
    findings = [*_release_check(db, workspace_id, product_id, names, now), *_payment_check(daily, deployments)]
    return {
        "has_data": True, "compared_days": COMPARE_DAYS, "metrics": metrics, "daily": daily, "deployments": deployments,
        "findings": findings, "questions": _questions(names, bool(deployments), total > 0),
    }


def _daily(db: Session, scope: list, names: set[str], now: datetime) -> list[dict[str, Any]]:
    day = (func.date(func.timezone("UTC", ProductEvent.event_timestamp)) if db.get_bind().dialect.name == "postgresql"
           else func.date(ProductEvent.event_timestamp))
    actor = func.coalesce(ProductEvent.user_id, ProductEvent.anonymous_id)
    first = now.date() - timedelta(days=SERIES_DAYS - 1)

    def users(event_name: str):
        return func.count(func.distinct(case((ProductEvent.event_name == event_name, actor))))

    rows = {
        str(row[0]): row for row in db.execute(
            select(day, func.count(func.distinct(actor)), users("checkout_started"), users("payment_completed"), users("payment_failed"))
            .where(*scope, ProductEvent.event_timestamp >= datetime.combine(first, time.min, timezone.utc), ProductEvent.event_timestamp <= now)
            .group_by(day))
    }
    series = []
    for offset in range(SERIES_DAYS):
        label = (first + timedelta(days=offset)).isoformat()
        row = rows.get(label, (label, 0, 0, 0, 0))
        series.append({"day": label, "active_users": row[1], "checkout_users": row[2], "purchasers": row[3], "payment_failures": row[4]})
    return series


def _release_check(db: Session, workspace_id: str, product_id: str, names: set[str], now: datetime) -> list[dict[str, Any]]:
    """Compare checkout before and after the latest release, scanning every segment."""
    steps = [step for step in FUNNELS["checkout"] if step in names]
    recent = production_deployments(db, workspace_id=workspace_id, product_id=product_id, start_at=now - timedelta(days=45), end_at=now - timedelta(days=2))
    if len(steps) < 2 or steps[-1] != "payment_completed" or not recent:
        return []
    deployment, release = max(recent, key=lambda pair: as_utc(pair[0].deployed_at))
    boundary = as_utc(deployment.deployed_at)
    after_end = min(now, boundary + timedelta(days=CHECK_WINDOW_DAYS))
    facts = collect_diagnostics(
        db, workspace_id=workspace_id, product_id=product_id, question="checkout", steps=steps, filters={}, feature_keys=[], event_names=names, sign=-1,
        boundary=boundary, before_days=max(3.0, (after_end - boundary).total_seconds() / 86400), after_end=after_end, release=release, deployment=deployment)
    worst = facts.worst_step
    if worst is None:
        return []
    text = (f"{sentence(step_label(worst['from_step']))} to {step_label(worst['to_step'])} fell from {pct(worst['before']['conversion_rate'])} to "
            f"{pct(worst['after']['conversion_rate'])} after {release.name} ({release.version}).")
    named = next((s for s in facts.segments if s["statistically_significant"] and s["versus_rest"] < 0), None)
    who = {}
    if named:
        who = {named["dimension"]: named["value"]}
        text += f" {sentence(segment_label(who))} changed most."
    question = f"Why did checkout conversion drop{' for ' + segment_label(who) if who and named['dimension'] in ('operating_system', 'user_type', 'device', 'acquisition_channel') else ''} after release {release.version}?"
    return [{"severity": "high", "title": f"Checkout got worse after {release.version}", "text": text, "question": question}]


def _payment_check(daily: list[dict[str, Any]], deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days = [date.fromisoformat(item["day"]) for item in daily]
    _, anomalies = detect_rolling_anomalies(
        days=days, values=[float(item["payment_failures"]) for item in daily], detection_start=days[5], rolling_window_days=7,
        minimum_baseline_periods=5, z_threshold=4.0)
    rises = [item for item in anomalies if item["direction"] == "increase" and item["observed_value"] >= item["baseline_mean"] + 5]
    if not rises:
        return []
    peak = max(rises, key=lambda item: item["observed_value"])
    near = [d["version"] for d in deployments if 0 <= (peak["day"] - date.fromisoformat(d["deployed_at"][:10])).days <= 2]
    return [{
        "severity": "medium", "title": f"Payment failures spiked on {peak['day'].isoformat()}",
        "text": f"{peak['observed_value']:.0f} users had a failed payment, against a usual {peak['baseline_mean']:.1f} a day."
                + (f" {', '.join(near)} was deployed at about the same time." if near else ""),
        "question": "Did a deployment coincide with the increase in payment failures?",
    }]


def _questions(names: set[str], has_deployments: bool, has_feedback: bool) -> list[str]:
    questions = []
    if "payment_completed" in names:
        if has_deployments:
            questions.append("Why did checkout conversion decrease among first-time Android users after the latest release?")
        questions.append("What is checkout conversion by operating system?")
    if "payment_failed" in names:
        questions.append("Did a deployment coincide with the increase in payment failures?")
    if has_feedback:
        questions.append("Which product areas have the most negative feedback?")
    if "onboarding_completed" in names:
        questions.append("Are first-time Android users abandoning onboarding more than returning users?")
    questions.append("Is the retention decline concentrated in a particular acquisition channel or app version?")
    return questions
