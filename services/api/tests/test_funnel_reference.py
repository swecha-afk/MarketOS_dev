"""Compare the SQL funnel with a direct in-memory definition on random event streams."""

import random
from datetime import datetime, timedelta, timezone

from app.models import Product, ProductEvent
from app.services.funnel_analytics import sequential_funnel_counts
from tests.helpers import database, product, register

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def reference(events, steps, device):
    counts = [0] * len(steps)
    for actor in {item["actor"] for item in events}:
        reached = None
        for index, step in enumerate(steps):
            times = [e["at"] for e in events if e["actor"] == actor and e["name"] == step
                     and (reached is None or e["at"] > reached) and (index > 0 or device is None or e["device"] == device)]
            if not times:
                break
            reached = min(times)
            counts[index] += 1
    return counts


def test_sql_funnel_matches_its_definition(client):
    product_id = product(client, register(client))
    rng = random.Random(4)
    with database(client) as db:
        workspace_id = db.get(Product, product_id).workspace_id
        for trial in range(6):
            db.query(ProductEvent).delete()
            events = []
            for number in range(200):
                anonymous = rng.random() < 0.3
                # The same identifier as a user and as an anonymous visitor is two different people.
                name = f"p{rng.randint(0, 11)}"
                item = {"actor": (anonymous, name), "name": rng.choice("abcd"), "at": START + timedelta(hours=rng.randint(0, 60)), "device": rng.choice(["mobile", "desktop", None])}
                events.append(item)
                db.add(ProductEvent(
                    workspace_id=workspace_id, product_id=product_id, event_id=f"{trial}-{number}", event_name=item["name"], event_timestamp=item["at"],
                    user_id=None if anonymous else name, anonymous_id=name if anonymous else None, session_id="s", device=item["device"], properties={}))
            db.commit()
            for steps in (["a", "b"], ["a", "b", "c", "d"], ["a", "b", "a"], ["d", "d"]):
                for device in (None, "mobile"):
                    actual = sequential_funnel_counts(
                        db, workspace_id=workspace_id, product_id=product_id, steps=steps, start_at=START, end_at=START + timedelta(days=9),
                        entry_filters={"device": device} if device else None)
                    assert actual == reference(events, steps, device), (trial, steps, device)
