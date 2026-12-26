def register_and_create_product(client, email="events@shopease.demo"):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Event Analyst",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    response = client.post(
        "/api/v1/products",
        json={"name": "ShopEase Store", "slug": "store"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def event_payload(product_id, event_id="evt-1", **overrides):
    payload = {
        "event_id": event_id,
        "product_id": product_id,
        "event_name": "product_viewed",
        "event_timestamp": "2026-12-01T10:00:00+05:30",
        "user_id": "customer-1",
        "session_id": "session-1",
        "device": "mobile",
        "operating_system": "Android",
        "platform": "android",
        "app_version": "1.4.0",
        "country": "IN",
        "user_type": "new",
        "acquisition_channel": "organic",
        "properties": {"sku": "sku-123"},
    }
    payload.update(overrides)
    return payload


def test_single_batch_ingestion_deduplicates_and_supports_pagination(client):
    product_id = register_and_create_product(client)

    first = client.post("/api/v1/events", json=event_payload(product_id))
    assert first.status_code == 201
    assert first.json() == {"input_count": 1, "inserted_count": 1, "duplicate_count": 0}

    duplicate = client.post("/api/v1/events", json=event_payload(product_id))
    assert duplicate.status_code == 201
    assert duplicate.json()["inserted_count"] == 0
    assert duplicate.json()["duplicate_count"] == 1

    batch = client.post(
        "/api/v1/events/batch",
        json={
            "events": [
                event_payload(product_id, "evt-2", event_name="checkout_started"),
                event_payload(product_id, "evt-2", event_name="checkout_started"),
            ]
        },
    )
    assert batch.status_code == 200
    assert batch.json() == {"input_count": 2, "inserted_count": 1, "duplicate_count": 1}

    page = client.get("/api/v1/events?limit=1&offset=0")
    assert page.status_code == 200
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1
    assert page.json()["limit"] == 1


def test_ingestion_rejects_invalid_timestamp_and_cross_workspace_product(client):
    own_product = register_and_create_product(client, "first@shopease.demo")
    with TestClient(app) as second_client:
        second_product = register_and_create_product(second_client, "second@shopease.demo")

    invalid_timestamp = client.post(
        "/api/v1/events",
        json=event_payload(own_product, "naive-time", event_timestamp="2026-12-01T10:00:00"),
    )
    assert invalid_timestamp.status_code == 422

    cross_workspace = client.post(
        "/api/v1/events",
        json=event_payload(second_product, "foreign-product"),
    )
    assert cross_workspace.status_code == 404

    invalid_range = client.get(
        "/api/v1/events?start_at=2026-12-02T00:00:00Z&end_at=2026-12-01T00:00:00Z"
    )
    assert invalid_range.status_code == 422


def test_mixed_batch_inserts_valid_events_and_reports_invalid_events(client):
    product_id = register_and_create_product(client, "mixed-batch@shopease.demo")
    response = client.post(
        "/api/v1/events/batch",
        json={
            "events": [
                event_payload(product_id, "mixed-valid"),
                {
                    "product_id": product_id,
                    "event_name": "checkout_started",
                    "event_timestamp": "2026-12-01T10:00:00",
                    "user_id": "customer-invalid",
                    "session_id": "session-invalid",
                },
            ]
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["inserted_count"] == 1
    assert response.json()["detail"]["invalid_events"][0]["index"] == 1
    page = client.get("/api/v1/events")
    assert page.status_code == 200
    assert page.json()["total"] == 1
from fastapi.testclient import TestClient

from app.main import app


