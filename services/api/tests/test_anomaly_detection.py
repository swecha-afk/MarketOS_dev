from datetime import date, timedelta

from app.services.anomaly_detection import detect_rolling_anomalies


def test_rolling_baseline_marks_deviation_without_claiming_causation():
    days = [date(2026, 12, 1) + timedelta(days=index) for index in range(8)]
    values = [10, 10, 10, 10, 10, 10, 10, 25]
    points, anomalies = detect_rolling_anomalies(
        days=days,
        values=values,
        detection_start=days[7],
        rolling_window_days=7,
        minimum_baseline_periods=5,
        z_threshold=3,
    )
    assert len(anomalies) == 1
    assert anomalies[0]["direction"] == "increase"
    assert anomalies[0]["confirmed_product_issue"] is False
    assert points[-1]["is_anomaly"] is True


def test_rolling_baseline_does_not_flag_stable_values_and_requires_history():
    days = [date(2026, 12, 1) + timedelta(days=index) for index in range(8)]
    points, anomalies = detect_rolling_anomalies(
        days=days,
        values=[0] * len(days),
        detection_start=days[0],
        rolling_window_days=7,
        minimum_baseline_periods=5,
        z_threshold=3,
    )
    assert anomalies == []
    assert points[0]["baseline_mean"] is None


def test_missing_metric_days_are_ignored_by_the_rolling_baseline():
    days = [date(2026, 12, 1) + timedelta(days=index) for index in range(7)]
    points, anomalies = detect_rolling_anomalies(
        days=days,
        values=[10, 10, 10, 10, 10, None, None],
        detection_start=days[5],
        rolling_window_days=7,
        minimum_baseline_periods=5,
        z_threshold=3,
    )
    assert points[5]["baseline_mean"] == 10
    assert points[5]["value"] is None
    assert points[5]["is_anomaly"] is False
    assert anomalies == []


def test_anomaly_endpoint_returns_observations_with_explicit_uncertainty(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "anomalies@shopease.demo",
            "full_name": "Anomaly Analyst",
            "password": "password123",
            "workspace_name": "Anomaly Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    product_id = product.json()["id"]
    events = []
    for day_index in range(8):
        day = date(2026, 12, 1) + timedelta(days=day_index)
        event_count = 1 if day_index < 7 else 10
        for event_index in range(event_count):
            events.append(
                {
                    "event_id": f"anomaly-{day_index}-{event_index}",
                    "product_id": product_id,
                    "event_name": "product_viewed",
                    "event_timestamp": f"{day.isoformat()}T12:00:00Z",
                    "user_id": f"user-{day_index}-{event_index}",
                    "session_id": f"session-{day_index}-{event_index}",
                }
            )
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200

    response = client.post(
        "/api/v1/analytics/anomalies",
        json={
            "event_name": "product_viewed",
            "metric": "unique_users",
            "start_at": "2026-12-08T00:00:00Z",
            "end_at": "2026-12-08T23:59:59Z",
            "product_id": product_id,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert len(result["anomalies"]) == 1
    anomaly = result["anomalies"][0]
    assert anomaly["observed_value"] == 10
    assert anomaly["classification"] == "observed_anomaly"
    assert anomaly["confirmed_product_issue"] is False
    assert "not confirmed product issues" in result["interpretation"]


def test_funnel_conversion_anomaly_uses_same_day_conversion_and_known_baseline(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "conversion-anomalies@shopease.demo",
            "full_name": "Conversion Analyst",
            "password": "password123",
            "workspace_name": "Conversion Anomaly Shop",
        },
    )
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    product_id = product.json()["id"]

    events = []
    for day_index in range(7):
        day = date(2026, 12, 1) + timedelta(days=day_index)
        entrant_count = 5 if day_index == 6 else 4
        converted_count = 3 if day_index == 6 else 2
        for user_index in range(entrant_count):
            user_id = f"baseline-{day_index}-{user_index}"
            events.append(
                {
                    "event_id": f"entry-{day_index}-{user_index}",
                    "product_id": product_id,
                    "event_name": "app_opened",
                    "event_timestamp": f"{day.isoformat()}T10:00:00Z",
                    "user_id": user_id,
                    "session_id": f"session-{user_id}",
                }
            )
            if user_index < converted_count:
                events.append(
                    {
                        "event_id": f"conversion-{day_index}-{user_index}",
                        "product_id": product_id,
                        "event_name": "payment_completed",
                        "event_timestamp": f"{day.isoformat()}T10:01:00Z",
                        "user_id": user_id,
                        "session_id": f"session-{user_id}",
                    }
                )

    cross_day_user = "cross-day-user"
    events.extend(
        [
            {
                "event_id": "cross-day-entry",
                "product_id": product_id,
                "event_name": "app_opened",
                "event_timestamp": "2026-12-07T23:59:00Z",
                "user_id": cross_day_user,
                "session_id": "cross-day-session",
            },
            {
                "event_id": "cross-day-completion",
                "product_id": product_id,
                "event_name": "payment_completed",
                "event_timestamp": "2026-12-08T00:01:00Z",
                "user_id": cross_day_user,
                "session_id": "cross-day-session",
            },
        ]
    )
    for user_index in range(8):
        user_id = f"affected-{user_index}"
        events.append(
            {
                "event_id": f"affected-entry-{user_index}",
                "product_id": product_id,
                "event_name": "app_opened",
                "event_timestamp": "2026-12-08T10:00:00Z",
                "user_id": user_id,
                "session_id": f"affected-session-{user_index}",
            }
        )
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200

    response = client.post(
        "/api/v1/analytics/anomalies",
        json={
            "metric": "funnel_conversion",
            "steps": ["app_opened", "payment_completed"],
            "start_at": "2026-12-08T00:00:00Z",
            "end_at": "2026-12-08T23:59:59Z",
            "product_id": product_id,
            "rolling_window_days": 7,
            "minimum_baseline_periods": 5,
            "z_threshold": 3,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["metric"] == "funnel_conversion"
    assert result["steps"] == ["app_opened", "payment_completed"]
    assert len(result["points"]) == 1
    assert result["points"][0]["value"] == 0
    assert len(result["anomalies"]) == 1
    anomaly = result["anomalies"][0]
    assert anomaly["observed_value"] == 0
    assert anomaly["baseline_mean"] == 0.5
    assert anomaly["direction"] == "decrease"
    assert anomaly["classification"] == "observed_anomaly"
    assert anomaly["confirmed_product_issue"] is False


def test_funnel_conversion_anomaly_requires_valid_steps(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "invalid-anomaly@shopease.demo",
            "full_name": "Invalid Anomaly Analyst",
            "password": "password123",
            "workspace_name": "Invalid Anomaly Shop",
        },
    )
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    response = client.post(
        "/api/v1/analytics/anomalies",
        json={
            "metric": "funnel_conversion",
            "start_at": "2026-12-08T00:00:00Z",
            "end_at": "2026-12-08T23:59:59Z",
        },
    )
    assert response.status_code == 422
