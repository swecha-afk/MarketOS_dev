from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import Product, ProductEvent, TrackedProductUser
from app.schemas import ProductEventCreate


class UnknownProductError(ValueError):
    pass


def upsert_tracked_product_users(
    db: Session,
    workspace_id: str,
    events: Sequence[dict],
) -> None:
    users_by_key: dict[tuple[str, str], dict] = {}
    for event in events:
        user_id = event.get("user_id")
        if not user_id:
            continue
        key = (event["product_id"], user_id)
        if key not in users_by_key:
            users_by_key[key] = {
                "id": str(uuid4()),
                "workspace_id": workspace_id,
                "product_id": event["product_id"],
                "external_user_id": user_id,
                "registered_at": None,
            }
        if event["event_name"] == "user_registered":
            registered_at = users_by_key[key]["registered_at"]
            if registered_at is None or event["event_timestamp"] < registered_at:
                users_by_key[key]["registered_at"] = event["event_timestamp"]

    if not users_by_key:
        return

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        user_insert = postgres_insert(TrackedProductUser)
    elif dialect == "sqlite":
        user_insert = sqlite_insert(TrackedProductUser)
    else:
        raise RuntimeError(f"Event ingestion is unsupported for database dialect: {dialect}")

    user_statement = user_insert.values(list(users_by_key.values()))
    excluded_registration = user_statement.excluded.registered_at
    user_statement = user_statement.on_conflict_do_update(
        index_elements=["product_id", "external_user_id"],
        set_={
            "registered_at": case(
                (TrackedProductUser.registered_at.is_(None), excluded_registration),
                (excluded_registration.is_(None), TrackedProductUser.registered_at),
                (excluded_registration < TrackedProductUser.registered_at, excluded_registration),
                else_=TrackedProductUser.registered_at,
            )
        },
    )
    db.execute(user_statement)


def ingest_events(
    db: Session,
    workspace_id: str,
    events: Sequence[ProductEventCreate],
) -> tuple[int, int]:
    product_ids = {event.product_id for event in events}
    existing_product_ids = set(
        db.scalars(
            select(Product.id).where(
                Product.workspace_id == workspace_id,
                Product.id.in_(product_ids),
            )
        ).all()
    )
    missing_product_ids = product_ids - existing_product_ids
    if missing_product_ids:
        raise UnknownProductError("One or more product IDs are unavailable in this workspace")

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        event_insert = postgres_insert(ProductEvent)
    elif dialect == "sqlite":
        event_insert = sqlite_insert(ProductEvent)
    else:
        raise RuntimeError(f"Event ingestion is unsupported for database dialect: {dialect}")

    events_by_id = {
        event.event_id: event
        for event in reversed(events)
        if event.event_id is not None
    }
    values = [
        {
            **event.model_dump(),
            "workspace_id": workspace_id,
        }
        for event in events
    ]
    event_statement = event_insert.values(values)
    inserted_event_ids = db.execute(
        event_statement.on_conflict_do_nothing(
            index_elements=["workspace_id", "event_id"],
        ).returning(ProductEvent.event_id)
    ).scalars().all()
    accepted_events = [events_by_id[event_id] for event_id in inserted_event_ids]
    upsert_tracked_product_users(
        db,
        workspace_id,
        [event.model_dump() for event in accepted_events],
    )

    inserted = len(inserted_event_ids)
    db.commit()
    return inserted, len(events) - inserted
