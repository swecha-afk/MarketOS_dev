from datetime import timedelta


def register_workspace(client, email):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Intelligence Analyst",
            "password": "password123",
            "workspace_name": "Feedback Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    assert product.status_code == 201
    return product.json()["id"]


def test_feedback_ingestion_processing_filtering_and_duplicate_handling(client):
    product_id = register_workspace(client, "feedback-pipeline@shopease.demo")
    batch = {
        "feedback": [
            {
                "feedback_id": "feedback-1",
                "source": "support",
                "text": "The payment page keeps failing and freezes when I use checkout.",
                "submitted_at": "2026-12-20T10:00:00Z",
                "is_synthetic": True,
                "metadata": {"ticket": "T-100"},
            },
            {
                "feedback_id": "feedback-2",
                "source": "app_store",
                "text": "Search is fast and easy to use.",
                "submitted_at": "2026-12-21T10:00:00Z",
                "is_synthetic": True,
            },
        ]
    }
    response = client.post("/api/v1/feedback/batch", params={"product_id": product_id}, json=batch)
    assert response.status_code == 200
    assert response.json() == {"input_count": 2, "inserted_count": 2, "duplicate_count": 0}

    duplicate = client.post("/api/v1/feedback/batch", params={"product_id": product_id}, json=batch)
    assert duplicate.status_code == 200
    assert duplicate.json()["inserted_count"] == 0
    assert duplicate.json()["duplicate_count"] == 2

    page = client.get(
        "/api/v1/feedback",
        params={"product_id": product_id, "sentiment": "negative", "topic": "payments"},
    )
    assert page.status_code == 200
    assert page.json()["total"] == 1
    record = page.json()["items"][0]
    assert record["feature_key"] == "payment"
    assert record["issue_category"] == "bug_report"
    assert record["is_synthetic"] is True

    clusters = client.get("/api/v1/feedback/clusters/list", params={"product_id": product_id})
    assert clusters.status_code == 200
    assert len(clusters.json()) >= 1


def test_experiment_analysis_returns_correct_known_two_proportion_result(client):
    product_id = register_workspace(client, "experiments@shopease.demo")
    experiment = client.post(
        "/api/v1/experiments",
        params={"product_id": product_id},
        json={
            "experiment_key": "checkout-redesign",
            "name": "Checkout redesign",
            "hypothesis": "The redesign improves checkout completion.",
            "description": "Controlled ShopEase checkout experiment.",
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-15T00:00:00Z",
            "control_group": "control",
            "treatment_groups": ["checkout-v2"],
            "primary_metric": "checkout_completion",
            "secondary_metrics": ["payment_success"],
            "assignment": {"randomized": True, "unit": "user"},
            "status": "completed",
        },
    )
    assert experiment.status_code == 201
    experiment_id = experiment.json()["id"]

    analysis = client.post(
        f"/api/v1/experiments/{experiment_id}/analysis",
        json={
            "control_count": 1000,
            "control_conversions": 100,
            "treatment_count": 1000,
            "treatment_conversions": 130,
        },
    )
    assert analysis.status_code == 200
    result = analysis.json()
    assert result["control_rate"] == 0.1
    assert result["treatment_rate"] == 0.13
    assert abs(result["absolute_uplift"] - 0.03) < 1e-9
    assert result["confidence_interval_95"]["lower"] < result["absolute_uplift"]
    assert result["confidence_interval_95"]["upper"] > result["absolute_uplift"]
    assert result["sample_size_adequacy"] == "adequate_for_exploratory_two_proportion_test"


def test_unified_investigation_returns_traced_evidence(client):
    product_id = register_workspace(client, "investigation@shopease.demo")
    feedback = client.post(
        "/api/v1/feedback",
        params={"product_id": product_id},
        json={
            "feedback_id": "investigation-feedback",
            "source": "support",
            "text": "Payment failed and the checkout page froze.",
            "submitted_at": "2026-12-20T10:00:00Z",
            "is_synthetic": True,
        },
    )
    assert feedback.status_code == 201
    result = client.post(
        "/api/v1/investigations/evidence",
        params={
            "product_id": product_id,
            "question": "Why are payment users complaining?",
            "feature_key": "payment",
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-31T23:59:59Z",
        },
    )
    assert result.status_code == 200
    payload = result.json()
    assert payload["question"] == "Why are payment users complaining?"
    assert any(item["source"] == "feedback" for item in payload["evidence"])
    assert any(item["source"] == "events" for item in payload["evidence"])
    assert payload["limitations"]
