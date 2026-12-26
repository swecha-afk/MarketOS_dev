import json
from typing import Optional

from fastapi.testclient import TestClient

from app.main import app
from app.services.llm_provider import MockLLMProvider, get_llm_provider


def _create_user_and_product(client: TestClient, email: str) -> str:
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Investigation Analyst",
            "password": "password123",
            "workspace_name": f"Investigation {email.split('@')[0]}",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post(
        "/api/v1/products",
        json={"name": "ShopEase Store", "slug": "store"},
    )
    assert product.status_code == 201
    return product.json()["id"]


def _event(
    product_id: str,
    event_id: str,
    event_name: str,
    *,
    timestamp: str = "2026-12-10T10:00:00Z",
    user_id: str = "customer-1",
    device: str = "mobile",
    properties: Optional[dict] = None,
) -> dict:
    return {
        "event_id": event_id,
        "product_id": product_id,
        "event_name": event_name,
        "event_timestamp": timestamp,
        "user_id": user_id,
        "session_id": f"session-{event_id}",
        "device": device,
        "properties": properties or {},
    }


def _add_feature(client: TestClient, product_id: str, key: str = "checkout") -> None:
    response = client.post(
        "/api/v1/releases/features",
        params={"product_id": product_id},
        json={
            "key": key,
            "name": key.title(),
            "description": "ShopEase product feature",
            "area": "Checkout",
            "affected_platforms": ["web", "android"],
        },
    )
    assert response.status_code == 201


def _intent(**overrides) -> str:
    value = {
        "objective": "Investigate product activity",
        "product_area": None,
        "metrics": ["event_count"],
        "time_range": None,
        "event_names": ["product_viewed"],
        "funnel_steps": [],
        "segments": [],
        "cohorts": [],
        "cohort_periods": 6,
        "feature_keys": [],
        "release_ids": [],
        "hypotheses": [],
        "missing_information": [],
        "ambiguities": [],
    }
    value.update(overrides)
    return json.dumps(value)


def _run(client: TestClient, product_id: str, provider_json: str):
    provider = MockLLMProvider(provider_json)
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        response = client.post(
            "/api/v1/investigations/run",
            json={
                "product_id": product_id,
                "question": "Investigate the requested ShopEase product metric",
            },
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)
    return response, provider


def test_different_metrics_query_events_and_feedback(client):
    product_id = _create_user_and_product(client, "orchestration-metrics@shopease.demo")
    event_result = client.post(
        "/api/v1/events",
        json=_event(product_id, "metric-event", "product_viewed"),
    )
    assert event_result.status_code == 201
    feedback_result = client.post(
        "/api/v1/feedback",
        params={"product_id": product_id},
        json={
            "feedback_id": "negative-feedback",
            "source": "support",
            "text": "The payment keeps failing.",
            "submitted_at": "2026-12-10T11:00:00Z",
            "is_synthetic": True,
        },
    )
    assert feedback_result.status_code == 201

    events, _ = _run(
        client,
        product_id,
        _intent(metrics=["event_count"], event_names=["product_viewed"]),
    )
    feedback, _ = _run(
        client,
        product_id,
        _intent(metrics=["negative_feedback_volume"], event_names=[]),
    )

    assert events.status_code == 200
    assert events.json()["evidence"][0]["source"] == "events"
    assert events.json()["evidence"][0]["value"]["event_count"] == 1
    assert events.json()["evidence"][0]["reference_ids"]
    assert feedback.status_code == 200
    assert feedback.json()["evidence"][0]["source"] == "feedback"
    assert feedback.json()["evidence"][0]["value"]["record_count"] == 1
    assert feedback.json()["evidence"][0]["reference_ids"]


def test_event_count_and_unique_users_use_distinct_metrics(client):
    product_id = _create_user_and_product(client, "orchestration-unique@shopease.demo")
    inserted = client.post(
        "/api/v1/events/batch",
        json={
            "events": [
                _event(product_id, "repeat-event-1", "product_viewed", user_id="same-user"),
                _event(
                    product_id,
                    "repeat-event-2",
                    "product_viewed",
                    user_id="same-user",
                    timestamp="2026-12-10T10:01:00Z",
                ),
            ]
        },
    )
    assert inserted.status_code == 200

    event_count, _ = _run(
        client,
        product_id,
        _intent(metrics=["event_count"], event_names=["product_viewed"]),
    )
    unique_users, _ = _run(
        client,
        product_id,
        _intent(metrics=["unique_users"], event_names=["product_viewed"]),
    )

    assert event_count.json()["evidence"][0]["value"]["event_count"] == 2
    assert unique_users.json()["evidence"][0]["value"]["unique_users"] == 1
    assert "event_count" not in unique_users.json()["evidence"][0]["value"]


def test_product_area_and_segment_scope_filter_funnel_evidence(client):
    product_id = _create_user_and_product(client, "orchestration-segment@shopease.demo")
    _add_feature(client, product_id)
    events = [
        _event(product_id, "funnel-open", "app_opened", timestamp="2026-12-10T10:00:00Z", properties={"feature_key": "checkout"}),
        _event(product_id, "funnel-checkout", "checkout_started", timestamp="2026-12-10T10:01:00Z", properties={"feature_key": "checkout"}),
        _event(product_id, "funnel-payment", "payment_completed", timestamp="2026-12-10T10:02:00Z", properties={"feature_key": "checkout"}),
        _event(product_id, "unscoped-open", "app_opened", user_id="web-user", device="desktop", properties={}),
    ]
    inserted = client.post("/api/v1/events/batch", json={"events": events})
    assert inserted.status_code == 200
    response, _ = _run(
        client,
        product_id,
        _intent(
            product_area="Checkout",
            metrics=["segment_conversion"],
            event_names=[],
            funnel_steps=["app_opened", "checkout_started", "payment_completed"],
            segments=[{"dimension": "device", "value": None}],
            feature_keys=["checkout"],
        ),
    )

    assert response.status_code == 200
    results = response.json()["evidence"]
    assert len(results) == 1
    assert results[0]["value"]["dimension"] == "device"
    assert results[0]["value"]["segment"] == "mobile"
    assert results[0]["value"]["entered_users"] == 1
    assert results[0]["value"]["converted_users"] == 1


def test_release_impact_uses_catalog_release_and_comparison_range(client):
    product_id = _create_user_and_product(client, "orchestration-release@shopease.demo")
    release = client.post(
        "/api/v1/releases",
        params={"product_id": product_id},
        json={
            "name": "Checkout release",
            "version": "2.0.0",
            "released_at": "2026-12-15T12:00:00Z",
        },
    )
    assert release.status_code == 201
    release_id = release.json()["id"]
    deployment = client.post(
        f"/api/v1/releases/{release_id}/deployments",
        json={
            "environment": "production",
            "status": "succeeded",
            "deployed_at": "2026-12-15T12:00:00Z",
        },
    )
    assert deployment.status_code == 201
    journeys = [
        _event(product_id, "before-open", "app_opened", timestamp="2026-12-10T10:00:00Z", user_id="before"),
        _event(product_id, "before-checkout", "checkout_started", timestamp="2026-12-10T10:01:00Z", user_id="before"),
        _event(product_id, "before-payment", "payment_completed", timestamp="2026-12-10T10:02:00Z", user_id="before"),
        _event(product_id, "after-open", "app_opened", timestamp="2026-12-20T10:00:00Z", user_id="after"),
        _event(product_id, "after-checkout", "checkout_started", timestamp="2026-12-20T10:01:00Z", user_id="after"),
        _event(product_id, "after-payment", "payment_completed", timestamp="2026-12-20T10:02:00Z", user_id="after"),
    ]
    assert client.post("/api/v1/events/batch", json={"events": journeys}).status_code == 200

    response, _ = _run(
        client,
        product_id,
        _intent(
            metrics=["release_impact"],
            event_names=[],
            funnel_steps=["app_opened", "checkout_started", "payment_completed"],
            release_ids=[release_id],
            time_range={
                "start_at": "2026-12-01T00:00:00Z",
                "end_at": "2026-12-31T23:59:59Z",
            },
        ),
    )

    assert response.status_code == 200
    evidence = response.json()["evidence"][0]
    assert evidence["source"] == "releases"
    assert evidence["value"]["before"]["entered_users"] == 1
    assert evidence["value"]["after"]["entered_users"] == 1
    assert f"release:{release_id}" in evidence["reference_ids"]
    assert "does not establish causality" in evidence["value"]["interpretation"]


def test_anomaly_metric_is_reported_as_statistical_not_confirmed(client):
    product_id = _create_user_and_product(client, "orchestration-anomaly@shopease.demo")
    inserted = client.post(
        "/api/v1/events",
        json=_event(
            product_id,
            "anomaly-event",
            "app_opened",
            timestamp="2026-12-16T10:00:00Z",
        ),
    )
    assert inserted.status_code == 201

    response, _ = _run(
        client,
        product_id,
        _intent(
            metrics=["anomaly_activity"],
            event_names=["app_opened"],
            time_range={
                "start_at": "2026-12-16T00:00:00Z",
                "end_at": "2026-12-17T00:00:00Z",
            },
        ),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["statistical_findings"]
    finding = payload["statistical_findings"][0]
    assert finding["classification"] == "observed_statistical_anomaly"
    assert finding["confirmed_product_issue"] is False


def test_cohort_definitions_produce_different_database_evidence(client):
    product_id = _create_user_and_product(client, "orchestration-cohorts@shopease.demo")
    events = [
        _event(product_id, "journey-open", "app_opened", user_id="customer-open"),
        _event(
            product_id,
            "journey-purchase",
            "payment_completed",
            user_id="customer-purchase",
            timestamp="2026-12-11T10:00:00Z",
        ),
    ]
    inserted = client.post("/api/v1/events/batch", json={"events": events})
    assert inserted.status_code == 200

    first_activity, _ = _run(
        client,
        product_id,
        _intent(metrics=["cohort_retention"], event_names=[], cohorts=["first_activity"]),
    )
    first_purchase, _ = _run(
        client,
        product_id,
        _intent(metrics=["cohort_retention"], event_names=[], cohorts=["first_purchase"]),
    )

    assert first_activity.status_code == 200
    assert first_purchase.status_code == 200
    first_activity_rows = first_activity.json()["evidence"][0]["value"]["cohorts"]
    purchase_rows = first_purchase.json()["evidence"][0]["value"]["cohorts"]
    assert sum(row["users"] for row in first_activity_rows) == 2
    assert sum(row["users"] for row in purchase_rows) == 1
    assert first_activity.json()["evidence"][0]["value"]["cohort_definition"] == "first_activity"
    assert first_purchase.json()["evidence"][0]["value"]["cohort_definition"] == "first_purchase"


def test_model_interpreted_date_range_is_applied_and_no_data_is_insufficient(client):
    product_id = _create_user_and_product(client, "orchestration-date@shopease.demo")
    inserted = client.post(
        "/api/v1/events",
        json=_event(
            product_id,
            "date-boundary-event",
            "product_viewed",
            timestamp="2026-12-10T10:00:00Z",
        ),
    )
    assert inserted.status_code == 201
    bounded_intent = _intent(
        time_range={
            "start_at": "2026-12-09T00:00:00Z",
            "end_at": "2026-12-11T00:00:00Z",
        }
    )
    outside_intent = _intent(
        time_range={
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-02T00:00:00Z",
        }
    )

    included, _ = _run(client, product_id, bounded_intent)
    excluded, _ = _run(client, product_id, outside_intent)

    assert included.json()["period_source"] == "model_interpreted"
    assert included.json()["evidence"][0]["value"]["event_count"] == 1
    assert excluded.json()["status"] == "insufficient_evidence"
    assert excluded.json()["evidence"][0]["value"]["event_count"] == 0
    assert excluded.json()["evidence"][0]["reference_ids"] == []
    assert excluded.json()["evidence"][0]["status"] == "insufficient_evidence"


def test_unsupported_metric_and_ambiguous_intent_request_clarification(client):
    product_id = _create_user_and_product(client, "orchestration-unsupported@shopease.demo")
    unsupported, _ = _run(
        client,
        product_id,
        _intent(metrics=["revenue_growth"], event_names=[]),
    )
    ambiguous, _ = _run(
        client,
        product_id,
        _intent(metrics=[], event_names=[], missing_information=["Which event should be analyzed?"]),
    )

    assert unsupported.status_code == 200
    assert unsupported.json()["status"] == "clarification_required"
    assert unsupported.json()["evidence"] == []
    assert "supported metrics and catalog" in unsupported.json()["clarification_questions"][0]
    assert ambiguous.json()["status"] == "clarification_required"
    assert ambiguous.json()["evidence"] == []
    assert any("Which supported metric" in item for item in ambiguous.json()["clarification_questions"])


def test_workspace_isolation_and_unauthenticated_run(client):
    own_product = _create_user_and_product(client, "orchestration-own@shopease.demo")
    with TestClient(app) as foreign_client:
        foreign_product = _create_user_and_product(foreign_client, "orchestration-foreign@shopease.demo")

    anonymous = TestClient(app).post(
        "/api/v1/investigations/run",
        json={"product_id": own_product, "question": "Investigate the product event counts"},
    )
    assert anonymous.status_code == 401

    response, provider = _run(
        client,
        foreign_product,
        _intent(),
    )
    assert response.status_code == 404
    assert provider.calls == []


def test_conflicting_model_hypotheses_remain_unverified(client):
    product_id = _create_user_and_product(client, "orchestration-conflict@shopease.demo")
    inserted = client.post(
        "/api/v1/events",
        json=_event(product_id, "conflict-event", "product_viewed"),
    )
    assert inserted.status_code == 201
    response, _ = _run(
        client,
        product_id,
        _intent(
            hypotheses=[
                {"hypothesis": "Activity increased.", "evidence_to_check": ["Compare counts."]},
                {"hypothesis": "Activity decreased.", "evidence_to_check": ["Compare counts."]},
            ]
        ),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["hypothesis_evaluation"] == "not_performed"
    assert len(payload["interpretation"]["hypotheses"]) == 2
    assert payload["statistical_findings"] == []
    assert any("no causal conclusions" in item for item in payload["limitations"])
