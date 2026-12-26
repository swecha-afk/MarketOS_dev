from datetime import date, timedelta


def register_workspace(client, email="release@shopease.demo"):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Release Analyst",
            "password": "password123",
            "workspace_name": "Release Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    assert product.status_code == 201
    return product.json()["id"]


def test_release_feature_pr_deployment_mapping_and_detail(client):
    product_id = register_workspace(client)

    feature = client.post(
        "/api/v1/releases/features",
        params={"product_id": product_id},
        json={
            "key": "checkout",
            "name": "Checkout",
            "description": "Checkout handoff",
            "area": "Checkout",
            "owner": "checkout-team",
            "affected_platforms": ["ios", "android", "web"],
        },
    )
    assert feature.status_code == 201
    feature_id = feature.json()["id"]

    pr = client.post(
        "/api/v1/releases/pull-requests",
        params={"product_id": product_id},
        json={
            "number": 42,
            "title": "Improve checkout conversion",
            "description": "Adjust checkout handoff.",
            "status": "merged",
            "author": "engineer-1",
            "labels": ["checkout", "bug"],
            "affected_platforms": ["ios", "android"],
            "created_at": "2026-12-10T10:00:00Z",
            "merged_at": "2026-12-12T10:00:00Z",
        },
    )
    assert pr.status_code == 201
    pr_id = pr.json()["id"]

    mapped_pr_feature = client.post(
        f"/api/v1/releases/pull-requests/{pr_id}/features",
        json={"feature_id": feature_id, "affected_platforms": ["ios", "android"]},
    )
    assert mapped_pr_feature.status_code == 201

    release = client.post(
        "/api/v1/releases",
        params={"product_id": product_id},
        json={
            "name": "ShopEase Checkout Release",
            "version": "2.4.0",
            "description": "Checkout reliability update.",
            "status": "deployed",
            "released_at": "2026-12-15T12:00:00Z",
        },
    )
    assert release.status_code == 201
    release_id = release.json()["id"]

    assert client.post(
        f"/api/v1/releases/{release_id}/pull-requests",
        json={"pull_request_id": pr_id},
    ).status_code == 201
    assert client.post(
        f"/api/v1/releases/{release_id}/features",
        json={
            "feature_id": feature_id,
            "affected_platforms": ["ios", "android"],
            "change_summary": "Updated the checkout handoff.",
        },
    ).status_code == 201
    deployment = client.post(
        f"/api/v1/releases/{release_id}/deployments",
        json={
            "environment": "production",
            "status": "succeeded",
            "deployed_at": "2026-12-15T12:00:00Z",
            "commit_sha": "abcdef123456",
        },
    )
    assert deployment.status_code == 201

    detail = client.get(f"/api/v1/releases/{release_id}")
    assert detail.status_code == 200
    result = detail.json()
    assert result["name"] == "ShopEase Checkout Release"
    assert len(result["pull_requests"]) == 1
    assert len(result["features"]) == 1
    assert len(result["deployments"]) == 1

    listing = client.get(
        "/api/v1/releases",
        params={
            "product_id": product_id,
            "environment": "production",
            "status": "deployed",
            "feature_id": feature_id,
        },
    )
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [release_id]


def test_release_impact_compares_before_and_after_deployment(client):
    product_id = register_workspace(client, "impact@shopease.demo")
    release = client.post(
        "/api/v1/releases",
        params={"product_id": product_id},
        json={
            "name": "Payment Release",
            "version": "3.1.0",
            "description": "Payment update.",
            "status": "deployed",
            "released_at": "2026-12-15T12:00:00Z",
        },
    )
    release_id = release.json()["id"]
    assert client.post(
        f"/api/v1/releases/{release_id}/deployments",
        json={
            "environment": "production",
            "status": "succeeded",
            "deployed_at": "2026-12-15T12:00:00Z",
        },
    ).status_code == 201

    events = []
    for day_index in range(20):
        day = date(2026, 12, 1) + timedelta(days=day_index)
        for user_index in range(4):
            user_id = f"impact-{day_index}-{user_index}"
            events.append({
                "event_id": f"impact-entry-{day_index}-{user_index}",
                "product_id": product_id,
                "event_name": "app_opened",
                "event_timestamp": f"{day.isoformat()}T10:00:00Z",
                "user_id": user_id,
                "session_id": f"session-{day_index}-{user_index}",
                "operating_system": "iOS" if user_index % 2 == 0 else "Android",
            })
            if day_index < 14:
                completed = user_index < 3
            else:
                completed = user_index < 1
            if completed:
                events.append({
                    "event_id": f"impact-checkout-{day_index}-{user_index}",
                    "product_id": product_id,
                    "event_name": "checkout_started",
                    "event_timestamp": f"{day.isoformat()}T10:01:00Z",
                    "user_id": user_id,
                    "session_id": f"session-{day_index}-{user_index}",
                    "operating_system": "iOS" if user_index % 2 == 0 else "Android",
                })
                if day_index >= 14:
                    events.append({
                        "event_id": f"impact-payment-{day_index}-{user_index}",
                        "product_id": product_id,
                        "event_name": "payment_completed",
                        "event_timestamp": f"{day.isoformat()}T10:02:00Z",
                        "user_id": user_id,
                        "session_id": f"session-{day_index}-{user_index}",
                        "operating_system": "iOS" if user_index % 2 == 0 else "Android",
                    })
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200

    impact = client.post(
        f"/api/v1/releases/{release_id}/impact",
        json={
            "steps": ["app_opened", "checkout_started", "payment_completed"],
            "window_days": 14,
            "end_at": "2026-12-20T23:59:59Z",
            "segment_dimension": "operating_system",
        },
    )
    assert impact.status_code == 200
    result = impact.json()
    assert result["before"]["entered_users"] == 56
    assert result["before"]["converted_users"] == 1
    assert result["after"]["entered_users"] == 20
    assert result["after"]["converted_users"] == 5
    assert result["absolute_change"] > 0
    assert "does not establish causation" in result["evidence"]
    assert len(result["segment_before"]) == 2
    assert len(result["segment_after"]) == 2


def test_release_constraints_and_empty_history(client):
    product_id = register_workspace(client, "empty-release@shopease.demo")
    release = client.post(
        "/api/v1/releases",
        params={"product_id": product_id},
        json={
            "name": "Empty History",
            "version": "1.0.0",
            "released_at": "2026-12-15T12:00:00Z",
        },
    )
    assert release.status_code == 201
    release_id = release.json()["id"]

    impact = client.post(f"/api/v1/releases/{release_id}/impact", json={"window_days": 14})
    assert impact.status_code == 409
    assert "no deployment timestamp" in impact.json()["detail"]
