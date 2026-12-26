from datetime import timezone

import pytest
from pydantic import ValidationError

from app.schemas import ProductEventCreate


def event_payload(**overrides):
    payload = {
        "product_id": "product-1",
        "event_name": "checkout_started",
        "event_timestamp": "2026-12-23T10:00:00+05:30",
        "user_id": "customer-1",
        "session_id": "session-1",
        "properties": {"cart_items": 2},
    }
    payload.update(overrides)
    return payload


def test_event_schema_normalizes_offset_timestamp_and_generates_id():
    event = ProductEventCreate.model_validate(event_payload(country="in"))
    assert event.event_timestamp.tzinfo == timezone.utc
    assert event.event_timestamp.isoformat() == "2026-12-23T04:30:00+00:00"
    assert event.event_id
    assert event.country == "IN"


def test_event_schema_rejects_timezone_missing_timestamp_and_missing_identity():
    with pytest.raises(ValidationError, match="must include a timezone"):
        ProductEventCreate.model_validate(event_payload(event_timestamp="2026-12-23T10:00:00"))

    with pytest.raises(ValidationError, match="Provide either user_id or anonymous_id"):
        ProductEventCreate.model_validate(event_payload(user_id=None))


def test_event_schema_limits_custom_property_payload():
    with pytest.raises(ValidationError, match="32 KiB"):
        ProductEventCreate.model_validate(event_payload(properties={"long_value": "x" * 33_000}))
