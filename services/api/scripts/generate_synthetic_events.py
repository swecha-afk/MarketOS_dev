import argparse
import sys
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal  # noqa: E402
from app.models import Product, ProductEvent, Workspace  # noqa: E402
from app.services.event_ingestion import upsert_tracked_product_users  # noqa: E402
from app.services.synthetic_events import iter_shop_ease_events  # noqa: E402


def ensure_demo_product(db: Session, workspace_slug: str) -> Product:
    workspace = db.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if workspace is None:
        workspace = Workspace(
            id=str(uuid4()),
            name="ShopEase",
            slug=workspace_slug,
        )
        db.add(workspace)
        db.flush()

    product = db.scalar(
        select(Product).where(
            Product.workspace_id == workspace.id,
            Product.slug == "store",
        )
    )
    if product is None:
        product = Product(
            id=str(uuid4()),
            workspace_id=workspace.id,
            name="ShopEase Store",
            slug="store",
        )
        db.add(product)
        db.commit()
        db.refresh(product)
    return product


def write_batches(db: Session, events: Iterable[dict], batch_size: int) -> int:
    pending = []
    written = 0

    def insert_batch(rows: list[dict]) -> int:
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            statement = postgres_insert(ProductEvent).values(rows)
        elif dialect == "sqlite":
            statement = sqlite_insert(ProductEvent).values(rows)
        else:
            raise RuntimeError(f"Synthetic data generation is unsupported for database dialect: {dialect}")
        result = db.execute(
            statement.on_conflict_do_nothing(
                index_elements=["workspace_id", "event_id"],
            ).returning(ProductEvent.id)
        )
        inserted_ids = result.scalars().all()
        rows_by_id = {event["id"]: event for event in reversed(rows)}
        inserted_events = [rows_by_id[event_id] for event_id in inserted_ids]
        if inserted_events:
            upsert_tracked_product_users(
                db,
                inserted_events[0]["workspace_id"],
                inserted_events,
            )
        db.commit()
        return len(inserted_ids)

    for event in events:
        pending.append(event)
        if len(pending) >= batch_size:
            written += insert_batch(pending)
            pending.clear()
            print(f"Processed {written:,} new events", flush=True)
    if pending:
        written += insert_batch(pending)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate realistic ShopEase product event journeys.")
    parser.add_argument("--users", type=int, default=1000, help="Number of distinct tracked customers.")
    parser.add_argument("--sessions-per-user", type=int, default=1, help="Sessions generated for each customer.")
    parser.add_argument("--batch-size", type=int, default=5000, help="Rows per database transaction.")
    parser.add_argument("--seed", type=int, default=42, help="Seed for reproducible journeys.")
    parser.add_argument("--workspace-slug", default="shopease", help="Existing or newly created workspace slug.")
    parser.add_argument(
        "--scenario",
        choices=("baseline", "checkout_abandonment", "payment_failure"),
        default="baseline",
        help="Optional controlled ShopEase behavior scenario.",
    )
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")
    if args.users < 1 or args.sessions_per_user < 1:
        parser.error("--users and --sessions-per-user must be at least 1")

    with SessionLocal() as db:
        product = ensure_demo_product(db, args.workspace_slug)
        events = iter_shop_ease_events(
            workspace_id=product.workspace_id,
            product_id=product.id,
            user_count=args.users,
            sessions_per_user=args.sessions_per_user,
            seed=args.seed,
            scenario=args.scenario,
        )
        count = write_batches(db, events, args.batch_size)
    print(
        f"Inserted {count:,} new events for {args.users:,} ShopEase customers "
        f"(scenario: {args.scenario})."
    )


if __name__ == "__main__":
    main()
