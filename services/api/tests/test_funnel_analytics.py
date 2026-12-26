def setup_workspace_product(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "funnel@shopease.demo",
            "full_name": "Funnel Analyst",
            "password": "password123",
            "workspace_name": "Funnel Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post(
        "/api/v1/products",
        json={"name": "Store", "slug": "store"},
    )
    assert product.status_code == 201
    return product.json()["id"]


def event(product_id, user_id, event_id, name, timestamp, **overrides):
    payload = {
        "event_id": event_id,
        "product_id": product_id,
        "event_name": name,
        "event_timestamp": timestamp,
        "user_id": user_id,
        "session_id": f"session-{user_id}",
        "device": "mobile",
    }
    payload.update(overrides)
    return payload


def test_funnel_counts_unique_users_in_sequence_and_calculates_rates(client):
    product_id = setup_workspace_product(client)
    batch = [
        event(product_id, "user-a", "a-1", "app_opened", "2026-12-01T10:00:00Z"),
        event(product_id, "user-a", "a-2", "product_viewed", "2026-12-01T10:01:00Z"),
        event(product_id, "user-a", "a-3", "add_to_cart", "2026-12-01T10:02:00Z"),
        event(product_id, "user-a", "a-4", "checkout_started", "2026-12-01T10:03:00Z"),
        event(product_id, "user-b", "b-1", "app_opened", "2026-12-01T10:00:00Z"),
        event(product_id, "user-b", "b-2", "product_viewed", "2026-12-01T10:01:00Z"),
        event(product_id, "user-c", "c-1", "app_opened", "2026-12-01T10:00:00Z"),
        event(product_id, "user-d", "d-1", "product_viewed", "2026-12-01T10:00:00Z", device="desktop"),
        event(product_id, "user-d", "d-2", "app_opened", "2026-12-01T10:01:00Z", device="desktop"),
        event(product_id, "user-d", "d-3", "add_to_cart", "2026-12-01T10:02:00Z", device="desktop"),
    ]
    assert client.post("/api/v1/events/batch", json={"events": batch}).status_code == 200

    response = client.post(
        "/api/v1/analytics/funnel",
        json={
            "steps": ["app_opened", "product_viewed", "add_to_cart", "checkout_started"],
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-02T00:00:00Z",
            "product_id": product_id,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert [step["users"] for step in result["steps"]] == [4, 2, 1, 1]
    assert result["steps"][1]["conversion_from_previous"] == 0.5
    assert result["steps"][1]["dropoff_users"] == 2
    assert result["steps"][2]["dropoff_rate"] == 0.5
    assert result["entered_users"] == 4
    assert result["converted_users"] == 1
    assert result["overall_conversion_rate"] == 0.25

    segmented = client.post(
        "/api/v1/analytics/segments",
        json={
            "dimension": "device",
            "steps": ["app_opened", "product_viewed", "add_to_cart", "checkout_started"],
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-02T00:00:00Z",
            "product_id": product_id,
        },
    )
    assert segmented.status_code == 200
    by_device = {segment["segment"]: segment for segment in segmented.json()["segments"]}
    assert by_device["mobile"]["entered_users"] == 3
    assert by_device["mobile"]["converted_users"] == 1
    assert by_device["desktop"]["entered_users"] == 1
    assert by_device["desktop"]["overall_conversion_rate"] == 0


def test_funnel_handles_empty_ranges_and_rejects_invalid_definitions(client):
    setup_workspace_product(client)
    empty = client.post(
        "/api/v1/analytics/funnel",
        json={
            "steps": ["app_opened", "purchase_completed"],
            "start_at": "2026-11-01T00:00:00Z",
            "end_at": "2026-11-02T00:00:00Z",
        },
    )
    assert empty.status_code == 200
    assert empty.json()["overall_conversion_rate"] == 0
    assert empty.json()["steps"][0]["users"] == 0

    invalid = client.post(
        "/api/v1/analytics/funnel",
        json={
            "steps": ["app_opened", "app_opened"],
            "start_at": "2026-11-01T00:00:00",
            "end_at": "2026-11-02T00:00:00",
        },
    )
    assert invalid.status_code == 422

    invalid_dimension = client.post(
        "/api/v1/analytics/segments",
        json={
            "dimension": "browser",
            "steps": ["app_opened", "checkout_started"],
            "start_at": "2026-11-01T00:00:00Z",
            "end_at": "2026-11-02T00:00:00Z",
        },
    )
    assert invalid_dimension.status_code == 422


def test_funnel_trends_calculate_daily_same_day_conversion(client):
    product_id = setup_workspace_product(client)
    batch = [
        event(product_id, "trend-a", "ta-1", "app_opened", "2026-12-01T10:00:00Z"),
        event(product_id, "trend-a", "ta-2", "checkout_started", "2026-12-01T10:01:00Z"),
        event(product_id, "trend-b", "tb-1", "app_opened", "2026-12-01T11:00:00Z"),
        event(product_id, "trend-b", "tb-2", "checkout_started", "2026-12-02T10:01:00Z"),
        event(product_id, "trend-c", "tc-1", "app_opened", "2026-12-02T10:00:00Z"),
        event(product_id, "trend-c", "tc-2", "checkout_started", "2026-12-02T10:01:00Z"),
    ]
    assert client.post("/api/v1/events/batch", json={"events": batch}).status_code == 200
    response = client.post(
        "/api/v1/analytics/trends",
        json={
            "steps": ["app_opened", "checkout_started"],
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-02T23:59:59Z",
            "product_id": product_id,
        },
    )
    assert response.status_code == 200
    assert [point["entered_users"] for point in response.json()["points"]] == [2, 1]
    assert [point["converted_users"] for point in response.json()["points"]] == [1, 1]
    assert [point["conversion_rate"] for point in response.json()["points"]] == [0.5, 1]
