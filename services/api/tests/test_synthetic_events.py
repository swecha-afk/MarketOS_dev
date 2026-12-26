from datetime import datetime, timezone

import pytest

from app.services.synthetic_events import iter_shop_ease_events
from app.services.synthetic_engineering import iter_shop_ease_engineering


def test_synthetic_journeys_are_reproducible_consistent_and_ordered():
    fixed_now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    first = list(
        iter_shop_ease_events(
            workspace_id="workspace-1",
            product_id="product-1",
            user_count=20,
            sessions_per_user=2,
            seed=123,
            now=fixed_now,
        )
    )
    again = list(
        iter_shop_ease_events(
            workspace_id="workspace-1",
            product_id="product-1",
            user_count=20,
            sessions_per_user=2,
            seed=123,
            now=fixed_now,
        )
    )

    assert first == again
    assert len({event["event_id"] for event in first}) == len(first)
    registrations = [event for event in first if event["event_name"] == "user_registered"]
    assert registrations
    for registration in registrations:
        first_activity = min(
            event["event_timestamp"]
            for event in first
            if event["user_id"] == registration["user_id"] and event["event_name"] == "app_opened"
        )
        assert registration["event_timestamp"] < first_activity
    assert {event["event_name"] for event in first}.issuperset(
        {"app_opened", "product_viewed", "add_to_cart"}
    )
    users = {event["user_id"] or event["anonymous_id"] for event in first}
    assert len(users) == 20
    for session_id in {event["session_id"] for event in first}:
        session = [event for event in first if event["session_id"] == session_id]
        assert [event["event_timestamp"] for event in session] == sorted(
            event["event_timestamp"] for event in session
        )
        assert len({event["user_id"] or event["anonymous_id"] for event in session}) == 1


def test_synthetic_journey_generator_rejects_invalid_sizes():
    with pytest.raises(ValueError, match="user_count"):
        list(iter_shop_ease_events(workspace_id="w", product_id="p", user_count=0))

    with pytest.raises(ValueError, match="scenario"):
        list(iter_shop_ease_events(workspace_id="w", product_id="p", user_count=1, scenario="unknown"))


def test_checkout_abandonment_scenario_marks_affected_users_and_stops_at_checkout():
    events = list(
        iter_shop_ease_events(
            workspace_id="workspace-1",
            product_id="product-1",
            user_count=20,
            seed=123,
            now=datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc),
            scenario="checkout_abandonment",
        )
    )
    affected_ids = {
        event["user_id"] or event["anonymous_id"]
        for event in events
        if event["properties"]["_synthetic_scenario"]["group"] == "affected"
    }
    assert affected_ids
    for affected_id in affected_ids:
        journey = [
            event for event in events
            if (event["user_id"] or event["anonymous_id"]) == affected_id
        ]
        event_names = [event["event_name"] for event in journey]
        assert event_names.count("checkout_started") >= 1
        assert "address_submitted" not in event_names
        assert all(
            event["properties"]["_synthetic_scenario"]["name"] == "checkout_abandonment"
            for event in journey
        )
        assert all(
            event["properties"]["_synthetic_scenario"]["expected_outcome"] == "checkout_abandonment"
            for event in journey
        )


def test_payment_failure_scenario_generates_ordered_failure_events_with_ground_truth():
    events = list(
        iter_shop_ease_events(
            workspace_id="workspace-1",
            product_id="product-1",
            user_count=20,
            seed=123,
            now=datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc),
            scenario="payment_failure",
        )
    )
    affected_ids = {
        event["user_id"] or event["anonymous_id"]
        for event in events
        if event["properties"]["_synthetic_scenario"]["group"] == "affected"
    }
    assert affected_ids
    for affected_id in affected_ids:
        journey = [
            event for event in events
            if (event["user_id"] or event["anonymous_id"]) == affected_id
        ]
        event_names = [event["event_name"] for event in journey]
        assert event_names.index("payment_initiated") < event_names.index("payment_failed")
        assert "payment_completed" not in event_names
        assert all(
            event["properties"]["_synthetic_scenario"]["expected_outcome"] == "payment_failure"
            for event in journey
        )
