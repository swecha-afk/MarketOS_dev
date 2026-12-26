import random
from datetime import datetime, timedelta, timezone
from typing import Iterator, Optional
from uuid import UUID, uuid5


_EVENT_NAMESPACE = UUID("afbf34f1-fc55-43c6-b2e1-9c4a4b8541d4")
_COUNTRIES = ("US", "GB", "CA", "AU", "IN", "DE")
_CHANNELS = ("organic", "paid_search", "social", "email", "referral")
_DEVICES = ("mobile", "desktop", "tablet")
_VERSIONS = ("1.8.2", "1.9.0", "2.0.0", "2.0.1")
_SCENARIOS = ("baseline", "checkout_abandonment", "payment_failure")


def iter_shop_ease_events(
    *,
    workspace_id: str,
    product_id: str,
    user_count: int,
    sessions_per_user: int = 1,
    seed: int = 42,
    now: Optional[datetime] = None,
    scenario: str = "baseline",
) -> Iterator[dict]:
    if user_count < 1:
        raise ValueError("user_count must be at least 1")
    if sessions_per_user < 1:
        raise ValueError("sessions_per_user must be at least 1")
    if scenario not in _SCENARIOS:
        raise ValueError(f"scenario must be one of: {', '.join(_SCENARIOS)}")

    rng = random.Random(seed)
    reference_time = now or datetime.now(timezone.utc)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("now must include a timezone")
    reference_time = reference_time.astimezone(timezone.utc)

    for user_number in range(user_count):
        user_key = f"{seed}:customer:{user_number}"
        user_id = str(uuid5(_EVENT_NAMESPACE, user_key))
        anonymous_id = None
        if rng.random() < 0.08:
            anonymous_id = str(uuid5(_EVENT_NAMESPACE, f"{user_key}:anonymous"))
            user_id = None

        device = rng.choices(_DEVICES, weights=(0.68, 0.27, 0.05), k=1)[0]
        operating_system = (
            rng.choice(("iOS", "Android")) if device == "mobile"
            else rng.choice(("Windows", "macOS", "Linux")) if device == "desktop"
            else rng.choice(("iPadOS", "Android"))
        )
        platform = "web" if device == "desktop" else "ios" if operating_system in ("iOS", "iPadOS") else "android"
        country = rng.choice(_COUNTRIES)
        channel = rng.choice(_CHANNELS)

        if scenario == "baseline":
            scenario_group = "baseline"
        else:
            scenario_group = "affected" if user_number % 4 == 0 else "control"
        expected_outcome = (
            scenario
            if scenario_group == "affected"
            else "normal_funnel"
            if scenario_group == "control"
            else "baseline"
        )
        first_session_start = reference_time - timedelta(
            days=rng.randint(0, 6) if scenario_group == "affected" else rng.randint(0, 89),
            seconds=rng.randint(0, 86_399),
        )
        first_session_id = str(uuid5(_EVENT_NAMESPACE, f"{user_key}:session:0"))
        scenario_properties = {
            "_synthetic_scenario": {
                "name": scenario,
                "group": scenario_group,
                "expected_outcome": expected_outcome,
            }
        }
        if user_id is not None:
            registered_at = first_session_start - timedelta(
                days=rng.randint(1, 30),
                seconds=rng.randint(0, 86_399),
            )
            yield {
                "id": str(
                    uuid5(
                        _EVENT_NAMESPACE,
                        f"{workspace_id}:{product_id}:{seed}:record:{user_number}:registration",
                    )
                ),
                "workspace_id": workspace_id,
                "product_id": product_id,
                "event_id": str(uuid5(_EVENT_NAMESPACE, f"{seed}:{user_number}:registered")),
                "event_name": "user_registered",
                "event_timestamp": registered_at,
                "user_id": user_id,
                "anonymous_id": None,
                "session_id": first_session_id,
                "device": device,
                "operating_system": operating_system,
                "platform": platform,
                "app_version": rng.choice(_VERSIONS),
                "country": country,
                "user_type": "new",
                "acquisition_channel": channel,
                "properties": dict(scenario_properties),
            }

        session_day_offset = 0
        for session_number in range(sessions_per_user):
            session_id = str(uuid5(_EVENT_NAMESPACE, f"{user_key}:session:{session_number}"))
            if session_number:
                session_day_offset += rng.randint(1, 8)
            session_start = first_session_start + timedelta(days=session_day_offset)
            if session_number and session_start > reference_time:
                break  # Never emit events that haven't happened yet.
            user_type = "new" if session_number == 0 else "returning"
            steps = ["app_opened"]
            steps.extend(["product_viewed"] * rng.choices((1, 2, 3), weights=(0.68, 0.25, 0.07), k=1)[0])
            is_affected = scenario_group == "affected"
            if scenario == "checkout_abandonment" and is_affected:
                steps.append("add_to_cart")
                steps.append("checkout_started")
            elif scenario == "payment_failure" and is_affected:
                steps.extend(
                    [
                        "add_to_cart",
                        "checkout_started",
                        "address_submitted",
                        "payment_initiated",
                        "payment_failed",
                    ]
                )
            elif rng.random() < 0.70:
                steps.append("add_to_cart")
                if rng.random() < 0.80:
                    steps.append("checkout_started")
                    if rng.random() < 0.84:
                        steps.append("address_submitted")
                        if rng.random() < 0.92:
                            steps.append("payment_initiated")
                            payment_outcome = rng.random()
                            if payment_outcome < 0.03:
                                steps.append("payment_failed")
                            elif payment_outcome < 0.93:
                                steps.append("payment_completed")

            event_time = session_start
            for step_number, event_name in enumerate(steps):
                if step_number:
                    event_time += timedelta(seconds=rng.randint(4, 150))
                event_id = str(
                    uuid5(
                        _EVENT_NAMESPACE,
                        f"{seed}:{user_number}:{session_number}:{step_number}",
                    )
                )
                properties = {}
                if event_name == "product_viewed":
                    properties = {"sku": f"SKU-{rng.randint(1000, 9999)}", "category": rng.choice(("home", "apparel", "electronics"))}
                elif event_name == "add_to_cart":
                    properties = {"item_count": rng.randint(1, 3), "cart_value": round(rng.uniform(12, 280), 2)}
                elif event_name in ("payment_initiated", "payment_completed", "payment_failed"):
                    properties = {"provider": rng.choice(("stripe", "adyen")), "currency": "USD"}
                properties.update(scenario_properties)

                yield {
                    "id": str(
                        uuid5(
                            _EVENT_NAMESPACE,
                            f"{workspace_id}:{product_id}:{seed}:record:{user_number}:{session_number}:{step_number}",
                        )
                    ),
                    "workspace_id": workspace_id,
                    "product_id": product_id,
                    "event_id": event_id,
                    "event_name": event_name,
                    "event_timestamp": event_time,
                    "user_id": user_id,
                    "anonymous_id": anonymous_id,
                    "session_id": first_session_id if session_number == 0 else session_id,
                    "device": device,
                    "operating_system": operating_system,
                    "platform": platform,
                    "app_version": rng.choice(_VERSIONS),
                    "country": country,
                    "user_type": user_type,
                    "acquisition_channel": channel,
                    "properties": properties,
                }
