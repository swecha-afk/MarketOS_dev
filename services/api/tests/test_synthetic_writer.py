from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.main as app_main
from app.models import Product, ProductEvent, TrackedProductUser, Workspace
from app.services.synthetic_events import iter_shop_ease_events
from scripts.generate_synthetic_events import write_batches


def test_synthetic_writer_uses_bounded_idempotent_batches(client):
    with Session(app_main.engine) as db:
        workspace = Workspace(id="workspace-1", name="ShopEase", slug="shopease")
        product = Product(id="product-1", workspace_id=workspace.id, name="ShopEase Store", slug="store")
        db.add_all([workspace, product])
        db.commit()
        events = list(
            iter_shop_ease_events(
                workspace_id=workspace.id,
                product_id=product.id,
                user_count=12,
                sessions_per_user=2,
                seed=55,
            )
        )

        assert len(events) > 7
        assert write_batches(db, iter(events), batch_size=7) == len(events)
        assert db.scalar(select(func.count()).select_from(ProductEvent)) == len(events)
        tracked_users = db.scalar(select(func.count()).select_from(TrackedProductUser))
        registered_users = db.scalar(
            select(func.count())
            .select_from(TrackedProductUser)
            .where(TrackedProductUser.registered_at.is_not(None))
        )
        assert tracked_users > 0
        assert registered_users == tracked_users
        assert write_batches(db, iter(events), batch_size=7) == 0
        assert db.scalar(select(func.count()).select_from(ProductEvent)) == len(events)
