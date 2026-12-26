from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Union

from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session

from app.models import ProductEvent, TrackedProductUser


def _actor_type():
    return case(
        (ProductEvent.user_id.is_not(None), literal("user")),
        else_=literal("anonymous"),
    )


def _actor_id():
    return case(
        (ProductEvent.user_id.is_not(None), ProductEvent.user_id),
        else_=ProductEvent.anonymous_id,
    )


def _filters(workspace_id: str, end_at: datetime, product_id: Optional[str]):
    filters = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.event_timestamp <= end_at,
    ]
    if product_id is not None:
        filters.append(ProductEvent.product_id == product_id)
    return filters


def _utc_day(db: Session):
    if db.get_bind().dialect.name == "postgresql":
        return func.date(func.timezone("UTC", ProductEvent.event_timestamp))
    return func.date(ProductEvent.event_timestamp)


def _week_start(value: date) -> date:
    return value - timedelta(days=value.weekday())


def _as_date(value: Union[date, str]) -> date:
    return date.fromisoformat(value) if isinstance(value, str) else value


def _build_cohort_results(
    cohort_by_actor: dict[Hashable, date],
    activity_rows: Iterable[tuple[Hashable, Union[date, str]]],
    *,
    end_at: datetime,
    cohort_periods: int,
) -> list[dict]:
    if not cohort_by_actor:
        return []

    cohort_sizes: dict[date, int] = defaultdict(int)
    active_by_period: dict[date, set[tuple[int, Hashable]]] = defaultdict(set)
    for cohort_week in cohort_by_actor.values():
        cohort_sizes[cohort_week] += 1

    for actor, activity_day in activity_rows:
        cohort_week = cohort_by_actor.get(actor)
        if cohort_week is None:
            continue
        period_index = (_as_date(activity_day) - cohort_week).days // 7
        if 0 <= period_index < cohort_periods:
            active_by_period[cohort_week].add((period_index, actor))

    results = []
    for cohort_week in sorted(cohort_sizes):
        periods = []
        size = cohort_sizes[cohort_week]
        for period_index in range(cohort_periods):
            period_start = cohort_week + timedelta(days=7 * period_index)
            if period_start > end_at.date():
                break
            active_users = sum(
                1
                for active_period, _actor in active_by_period[cohort_week]
                if active_period == period_index
            )
            period_end = period_start + timedelta(days=7)
            complete = end_at >= datetime.combine(period_end, datetime.min.time(), timezone.utc)
            periods.append(
                {
                    "period_index": period_index,
                    "active_users": active_users,
                    "retention_rate": active_users / size if size else 0.0,
                    "complete": complete,
                }
            )
        results.append(
            {
                "cohort_week": datetime.combine(cohort_week, datetime.min.time(), timezone.utc),
                "users": size,
                "periods": periods,
            }
        )
    return results


def _first_event_cohorts(
    db: Session,
    *,
    workspace_id: str,
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str],
    cohort_periods: int,
    event_name: Optional[str] = None,
    feature_keys: Optional[Sequence[str]] = None,
) -> list[dict]:
    filters = _filters(workspace_id, end_at, product_id)
    if event_name is not None:
        filters.append(ProductEvent.event_name == event_name)
    if feature_keys:
        filters.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    actor_type = _actor_type()
    actor_id = _actor_id()
    first_event = (
        select(
            actor_type.label("actor_type"),
            actor_id.label("actor_id"),
            func.min(ProductEvent.event_timestamp).label("first_at"),
        )
        .where(*filters)
        .group_by(actor_type, actor_id)
        .subquery("first_cohort_event")
    )
    first_rows = db.execute(
        select(first_event.c.actor_type, first_event.c.actor_id, first_event.c.first_at).where(
            first_event.c.first_at >= start_at,
            first_event.c.first_at <= end_at,
        )
    ).all()
    cohort_by_actor: dict[tuple[str, str], date] = {}
    for row in first_rows:
        first_at = row.first_at
        if first_at.tzinfo is None:
            first_at = first_at.replace(tzinfo=timezone.utc)
        cohort_by_actor[(row.actor_type, row.actor_id)] = _week_start(first_at.date())
    if not cohort_by_actor:
        return []

    activity_day = _utc_day(db).label("activity_day")
    activity_filters = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.event_timestamp >= start_at,
        ProductEvent.event_timestamp <= end_at,
    ]
    if product_id:
        activity_filters.append(ProductEvent.product_id == product_id)
    if feature_keys:
        activity_filters.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    activity_rows = db.execute(
        select(actor_type.label("actor_type"), actor_id.label("actor_id"), activity_day)
        .where(*activity_filters)
        .distinct()
    ).all()
    return _build_cohort_results(
        cohort_by_actor,
        [
            ((row.actor_type, row.actor_id), _as_date(row.activity_day))
            for row in activity_rows
        ],
        end_at=end_at,
        cohort_periods=cohort_periods,
    )


def first_activity_cohorts(
    db: Session,
    *,
    workspace_id: str,
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
    cohort_periods: int = 6,
    feature_keys: Optional[Sequence[str]] = None,
) -> list[dict]:
    return _first_event_cohorts(
        db,
        workspace_id=workspace_id,
        start_at=start_at,
        end_at=end_at,
        product_id=product_id,
        cohort_periods=cohort_periods,
        feature_keys=feature_keys,
    )


def first_purchase_cohorts(
    db: Session,
    *,
    workspace_id: str,
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
    cohort_periods: int = 6,
    feature_keys: Optional[Sequence[str]] = None,
) -> list[dict]:
    return _first_event_cohorts(
        db,
        workspace_id=workspace_id,
        start_at=start_at,
        end_at=end_at,
        product_id=product_id,
        cohort_periods=cohort_periods,
        event_name="payment_completed",
        feature_keys=feature_keys,
    )


def registration_cohorts(
    db: Session,
    *,
    workspace_id: str,
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
    cohort_periods: int = 6,
    feature_keys: Optional[Sequence[str]] = None,
) -> list[dict]:
    registered_at = func.min(TrackedProductUser.registered_at).label("registered_at")
    user_filters = [
        TrackedProductUser.workspace_id == workspace_id,
        TrackedProductUser.registered_at.is_not(None),
        TrackedProductUser.registered_at <= end_at,
    ]
    if product_id:
        user_filters.append(TrackedProductUser.product_id == product_id)
    cohort_users = (
        select(
            TrackedProductUser.workspace_id.label("workspace_id"),
            TrackedProductUser.external_user_id.label("external_user_id"),
            registered_at,
        )
        .where(*user_filters)
        .group_by(TrackedProductUser.workspace_id, TrackedProductUser.external_user_id)
        .having(registered_at >= start_at)
        .subquery("registered_product_users")
    )
    registration_rows = db.execute(
        select(cohort_users.c.external_user_id, cohort_users.c.registered_at)
    ).all()
    cohort_by_actor: dict[str, date] = {}
    for row in registration_rows:
        registered_at_value = row.registered_at
        if registered_at_value.tzinfo is None:
            registered_at_value = registered_at_value.replace(tzinfo=timezone.utc)
        cohort_by_actor[row.external_user_id] = _week_start(registered_at_value.date())

    activity_day = _utc_day(db).label("activity_day")
    activity_filters = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.event_timestamp >= start_at,
        ProductEvent.event_timestamp <= end_at,
        ProductEvent.event_timestamp >= cohort_users.c.registered_at,
    ]
    if product_id:
        activity_filters.append(ProductEvent.product_id == product_id)
    if feature_keys:
        activity_filters.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    activity_rows = db.execute(
        select(ProductEvent.user_id, activity_day)
        .join(
            cohort_users,
            (ProductEvent.workspace_id == cohort_users.c.workspace_id)
            & (ProductEvent.user_id == cohort_users.c.external_user_id),
        )
        .where(*activity_filters)
        .distinct()
    ).all()
    return _build_cohort_results(
        cohort_by_actor,
        [(row.user_id, _as_date(row.activity_day)) for row in activity_rows],
        end_at=end_at,
        cohort_periods=cohort_periods,
    )


def segment_retention(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    start_at: datetime,
    end_at: datetime,
    dimension: Optional[str],
    filters: dict[str, str],
    feature_keys: Sequence[str] = (),
    horizon_days: int = 14,
) -> dict:
    """Return rate of newly seen users, earlier against more recent, by first-event dimension.

    Only users with a full observation horizon are counted, so recent users can't look
    artificially worse. A user returns when any event happens 1 to `horizon_days` days later.
    """
    from app.services.statistical_analysis import holm_adjust, two_proportion_comparison

    scope = _filters(workspace_id, end_at, product_id)
    if feature_keys:
        scope.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    actor_type, actor_id = _actor_type(), _actor_id()
    ranked = (
        select(
            actor_type.label("actor_type"), actor_id.label("actor_id"),
            ProductEvent.event_timestamp.label("first_at"),
            *(getattr(ProductEvent, name).label(name) for name in {*filters, *([dimension] if dimension else [])}),
            func.row_number().over(
                partition_by=(actor_type, actor_id), order_by=(ProductEvent.event_timestamp, ProductEvent.id)
            ).label("position"),
        )
        .where(*scope)
        .subquery("ranked_first_events")
    )
    last_eligible = end_at - timedelta(days=horizon_days)
    conditions = [ranked.c.position == 1, ranked.c.first_at >= start_at, ranked.c.first_at <= last_eligible]
    conditions += [ranked.c[name] == value for name, value in filters.items()]
    first_seen: dict[tuple[str, str], tuple[datetime, Optional[str]]] = {}
    for row in db.execute(select(ranked).where(*conditions)):
        at = row.first_at.replace(tzinfo=timezone.utc) if row.first_at.tzinfo is None else row.first_at
        first_seen[(row.actor_type, row.actor_id)] = (at, row._mapping[dimension] if dimension else "selected segment")

    returned: set[tuple[str, str]] = set()
    if first_seen:
        for kind, identifier, raw in db.execute(
            select(actor_type, actor_id, ProductEvent.event_timestamp)
            .where(*scope, ProductEvent.event_timestamp >= start_at).execution_options(yield_per=5000)
        ):
            entry = first_seen.get((kind, identifier))
            if entry is None:
                continue
            at = raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw
            if timedelta(days=1) <= at - entry[0] <= timedelta(days=horizon_days):
                returned.add((kind, identifier))
    midpoint = start_at + (last_eligible - start_at) / 2
    cells: dict[Optional[str], dict[str, list[int]]] = defaultdict(lambda: {"earlier": [0, 0], "recent": [0, 0]})
    overall = {"earlier": [0, 0], "recent": [0, 0]}
    for actor, (at, value) in first_seen.items():
        half = "earlier" if at < midpoint else "recent"
        for cell in (cells[value][half], overall[half]):
            cell[0] += 1
            cell[1] += actor in returned

    def summarize(name: Optional[str], halves: dict[str, list[int]]) -> dict:
        early, recent = halves["earlier"], halves["recent"]
        tested = (
            two_proportion_comparison(control_count=early[0], control_conversions=early[1],
                                      treatment_count=recent[0], treatment_conversions=recent[1])
            if early[0] and recent[0] else None
        )
        return {
            "segment": name if name is not None else "Unknown",
            "earlier": {"users": early[0], "returned": early[1], "rate": early[1] / early[0] if early[0] else None},
            "recent": {"users": recent[0], "returned": recent[1], "rate": recent[1] / recent[0] if recent[0] else None},
            "change": tested["absolute_uplift"] if tested else None,
            "p_value": tested["p_value"] if tested else None,
            "reliable": bool(tested) and min(early[0], recent[0]) >= 30,
        }

    rows = [summarize(name, halves) for name, halves in cells.items()]
    testable = [row for row in rows if row["reliable"]]
    for row, adjusted in zip(testable, holm_adjust([row["p_value"] for row in testable])):
        row["adjusted_p_value"] = adjusted
        row["statistically_significant"] = adjusted < 0.05
    rows.sort(key=lambda row: (not row["reliable"], row["change"] if row["change"] is not None else 0))
    return {
        "dimension": dimension, "horizon_days": horizon_days, "midpoint": midpoint.isoformat(),
        "overall": summarize("all", overall) if first_seen else None, "segments": rows[:25] if first_seen else [],
    }
