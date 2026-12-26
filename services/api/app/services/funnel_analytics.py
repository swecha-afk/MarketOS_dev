from datetime import date, datetime
from typing import Optional, Sequence

from sqlalchemy import and_, case, false, func, literal, select, true
from sqlalchemy.orm import Session

from app.models import ProductEvent

SEGMENT_DIMENSIONS = {
    "device",
    "operating_system",
    "app_version",
    "country",
    "user_type",
    "acquisition_channel",
}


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


def _filters(
    workspace_id: str,
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str],
    feature_keys: Optional[Sequence[str]] = None,
):
    conditions = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.event_timestamp >= start_at,
        ProductEvent.event_timestamp <= end_at,
    ]
    if product_id is not None:
        conditions.append(ProductEvent.product_id == product_id)
    if feature_keys:
        conditions.append(ProductEvent.properties["feature_key"].as_string().in_(feature_keys))
    return conditions


def _step_times(events, steps: Sequence[str], partition: Sequence[str], entry_column: str):
    """Add step_1..step_n: when each partition reached each step, in order, or NULL.

    Each step is the earliest matching event strictly after the previous step. This is one sort
    over the filtered events. Chained self-joins give the same answer but degrade to nested loops
    whenever PostgreSQL's row estimates are off, for example right after a bulk load.
    """
    current = events
    for index, event_name in enumerate(steps, start=1):
        columns = current.c
        reached = columns.event_name == event_name
        reached = (reached & columns[entry_column]) if index == 1 else (reached & (columns.event_timestamp > columns[f"step_{index - 1}"]))
        current = select(
            *columns,
            func.min(case((reached, columns.event_timestamp))).over(partition_by=[columns[name] for name in partition]).label(f"step_{index}"),
        ).subquery(f"funnel_step_{index}")
    return current


def sequential_funnel_counts(
    db: Session,
    *,
    workspace_id: str,
    steps: Sequence[str],
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
    entry_dimension: Optional[str] = None,
    entry_value: Optional[str] = None,
    entry_is_null: bool = False,
    feature_keys: Optional[Sequence[str]] = None,
    entry_filters: Optional[dict[str, str]] = None,
) -> list[int]:
    entry_conditions = []
    if entry_dimension is not None:
        if entry_dimension not in SEGMENT_DIMENSIONS:
            raise ValueError(f"Unsupported segment dimension: {entry_dimension}")
        segment_column = getattr(ProductEvent, entry_dimension)
        entry_conditions.append(segment_column.is_(None) if entry_is_null else segment_column == entry_value)
    for dimension, value in (entry_filters or {}).items():
        if dimension not in SEGMENT_DIMENSIONS:
            raise ValueError(f"Unsupported segment dimension: {dimension}")
        entry_conditions.append(getattr(ProductEvent, dimension) == value)

    events = select(
        _actor_type().label("actor_type"), _actor_id().label("actor_id"), ProductEvent.event_name, ProductEvent.event_timestamp,
        # Segments describe the entry event only. CASE keeps an unknown (NULL) dimension out.
        case((and_(true(), *entry_conditions), true()), else_=false()).label("is_entry"),
    ).where(
        *_filters(workspace_id, start_at, end_at, product_id, feature_keys), ProductEvent.event_name.in_(set(steps)),
    ).subquery("funnel_events")
    timed = _step_times(events, steps, ("actor_type", "actor_id"), "is_entry")
    names = [f"step_{index}" for index in range(1, len(steps) + 1)]
    actors = select(*(func.max(timed.c[name]).label(name) for name in names)).group_by(
        timed.c.actor_type, timed.c.actor_id).subquery("funnel_actors")
    return [int(value) for value in db.execute(select(*(func.count(actors.c[name]) for name in names))).one()]


def daily_sequential_funnel_counts(
    db: Session,
    *,
    workspace_id: str,
    steps: Sequence[str],
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
) -> list[tuple[date, int, int]]:
    day_expression = (
        func.date(func.timezone("UTC", ProductEvent.event_timestamp))
        if db.get_bind().dialect.name == "postgresql"
        else func.date(ProductEvent.event_timestamp)
    )
    filters = _filters(workspace_id, start_at, end_at, product_id)
    events = select(
        _actor_type().label("actor_type"), _actor_id().label("actor_id"), day_expression.label("day"),
        ProductEvent.event_name, ProductEvent.event_timestamp, true().label("is_entry"),
    ).where(*filters, ProductEvent.event_name.in_(set(steps))).subquery("funnel_events")
    timed = _step_times(events, steps, ("actor_type", "actor_id", "day"), "is_entry")
    actors = select(
        timed.c.day, func.max(timed.c.step_1).label("entered"), func.max(timed.c[f"step_{len(steps)}"]).label("converted"),
    ).group_by(timed.c.day, timed.c.actor_type, timed.c.actor_id).subquery("funnel_actors")
    rows = db.execute(
        select(
            actors.c.day, func.count(actors.c.entered).label("entered_users"), func.count(actors.c.converted).label("converted_users"),
        ).group_by(actors.c.day).having(func.count(actors.c.entered) > 0).order_by(actors.c.day)
    ).all()
    return [
        (
            row.day if isinstance(row.day, date) else date.fromisoformat(row.day),
            int(row.entered_users),
            int(row.converted_users),
        )
        for row in rows
    ]


def funnel_counts_by_segment(
    db: Session,
    *,
    workspace_id: str,
    dimension: str,
    steps: Sequence[str],
    start_at: datetime,
    end_at: datetime,
    product_id: Optional[str] = None,
    feature_keys: Optional[Sequence[str]] = None,
    entry_filters: Optional[dict[str, str]] = None,
) -> list[tuple[Optional[str], list[int]]]:
    if dimension not in SEGMENT_DIMENSIONS:
        raise ValueError(f"Unsupported segment dimension: {dimension}")

    segment_column = getattr(ProductEvent, dimension)
    other_conditions = [
        getattr(ProductEvent, name) == value for name, value in (entry_filters or {}).items()
    ]
    values = db.scalars(
        select(segment_column)
        .where(
            *_filters(workspace_id, start_at, end_at, product_id, feature_keys),
            ProductEvent.event_name == steps[0],
            *other_conditions,
        )
        .distinct()
        .order_by(segment_column)
        .limit(51)
    ).all()
    if len(values) > 50:
        raise ValueError("Too many segment values; narrow the date range or choose another dimension")

    return [
        (
            value,
            sequential_funnel_counts(
                db,
                workspace_id=workspace_id,
                steps=steps,
                start_at=start_at,
                end_at=end_at,
                product_id=product_id,
                entry_dimension=dimension,
                entry_value=value,
                entry_is_null=value is None,
                feature_keys=feature_keys,
                entry_filters=entry_filters,
            ),
        )
        for value in values
    ]
