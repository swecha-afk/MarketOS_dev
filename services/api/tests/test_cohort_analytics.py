def test_cohorts_use_first_activity_and_calculate_weekly_retention(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cohorts@shopease.demo",
            "full_name": "Cohort Analyst",
            "password": "password123",
            "workspace_name": "Cohort Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    product_id = product.json()["id"]
    events = [
        {
            "event_id": "cohort-a-week-0",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-08T10:00:00Z",
            "user_id": "cohort-a",
            "session_id": "a-1",
        },
        {
            "event_id": "cohort-a-week-1",
            "product_id": product_id,
            "event_name": "product_viewed",
            "event_timestamp": "2026-12-15T10:00:00Z",
            "user_id": "cohort-a",
            "session_id": "a-2",
        },
        {
            "event_id": "cohort-b-week-0",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-09T10:00:00Z",
            "user_id": "cohort-b",
            "session_id": "b-1",
        },
        {
            "event_id": "cohort-c-week-1",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-15T11:00:00Z",
            "user_id": "cohort-c",
            "session_id": "c-1",
        },
    ]
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200

    response = client.post(
        "/api/v1/analytics/cohorts",
        json={
            "start_at": "2026-12-07T00:00:00Z",
            "end_at": "2026-12-21T23:59:59Z",
            "product_id": product_id,
            "cohort_periods": 3,
        },
    )
    assert response.status_code == 200
    assert response.json()["cohort_definition"] == "first_product_activity_week"
    cohorts = {row["cohort_week"][:10]: row for row in response.json()["cohorts"]}
    first = cohorts["2026-12-07"]
    assert first["users"] == 2
    assert first["periods"][0]["active_users"] == 2
    assert first["periods"][1]["active_users"] == 1
    assert first["periods"][1]["retention_rate"] == 0.5
    assert first["periods"][2]["complete"] is False
    second = cohorts["2026-12-14"]
    assert second["users"] == 1
    assert second["periods"][0]["retention_rate"] == 1


def test_cohort_analysis_returns_empty_for_no_users(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "empty-cohorts@shopease.demo",
            "full_name": "Empty Cohort Analyst",
            "password": "password123",
            "workspace_name": "Empty Cohort Shop",
        },
    )
    assert registration.status_code == 201
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    response = client.post(
        "/api/v1/analytics/cohorts",
        json={
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-31T23:59:59Z",
        },
    )
    assert response.status_code == 200
    assert response.json()["cohorts"] == []


def test_registration_cohorts_use_registration_event_and_ignore_unregistered_users(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "registration-cohorts@shopease.demo",
            "full_name": "Registration Cohort Analyst",
            "password": "password123",
            "workspace_name": "Registration Cohort Shop",
        },
    )
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    product_id = product.json()["id"]
    events = [
        {
            "event_id": "reg-a",
            "product_id": product_id,
            "event_name": "user_registered",
            "event_timestamp": "2026-12-08T10:00:00Z",
            "user_id": "registered-a",
            "session_id": "a-1",
        },
        {
            "event_id": "activity-a-week-0",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-08T11:00:00Z",
            "user_id": "registered-a",
            "session_id": "a-1",
        },
        {
            "event_id": "activity-a-week-1",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-15T11:00:00Z",
            "user_id": "registered-a",
            "session_id": "a-2",
        },
        {
            "event_id": "reg-b",
            "product_id": product_id,
            "event_name": "user_registered",
            "event_timestamp": "2026-12-09T10:00:00Z",
            "user_id": "registered-b",
            "session_id": "b-1",
        },
        {
            "event_id": "activity-b-week-0",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-10T11:00:00Z",
            "user_id": "registered-b",
            "session_id": "b-1",
        },
        {
            "event_id": "activity-unregistered",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-08T12:00:00Z",
            "user_id": "unregistered-user",
            "session_id": "c-1",
        },
    ]
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200
    duplicate_registration = client.post(
        "/api/v1/events",
        json={**events[-1], "event_name": "user_registered"},
    )
    assert duplicate_registration.json()["duplicate_count"] == 1

    response = client.post(
        "/api/v1/analytics/cohorts",
        json={
            "start_at": "2026-12-07T00:00:00Z",
            "end_at": "2026-12-22T00:00:00Z",
            "product_id": product_id,
            "cohort_periods": 3,
            "cohort_definition": "registration",
        },
    )
    assert response.status_code == 200
    assert response.json()["cohort_definition"] == "registration_week"
    cohorts = response.json()["cohorts"]
    assert len(cohorts) == 1
    assert cohorts[0]["users"] == 2
    assert [period["active_users"] for period in cohorts[0]["periods"]] == [2, 1, 0]
    assert [period["retention_rate"] for period in cohorts[0]["periods"]] == [1, 0.5, 0]
    assert cohorts[0]["periods"][2]["complete"] is False


def test_first_purchase_cohorts_use_first_payment_completion(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "purchase-cohorts@shopease.demo",
            "full_name": "Purchase Cohort Analyst",
            "password": "password123",
            "workspace_name": "Purchase Cohort Shop",
        },
    )
    client.headers.update({"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]})
    product = client.post("/api/v1/products", json={"name": "Store", "slug": "store"})
    product_id = product.json()["id"]
    events = [
        {
            "event_id": "purchase-a",
            "product_id": product_id,
            "event_name": "payment_completed",
            "event_timestamp": "2026-12-08T10:00:00Z",
            "user_id": "buyer-a",
            "session_id": "a-1",
        },
        {
            "event_id": "activity-a",
            "product_id": product_id,
            "event_name": "app_opened",
            "event_timestamp": "2026-12-15T10:00:00Z",
            "user_id": "buyer-a",
            "session_id": "a-2",
        },
        {
            "event_id": "purchase-b",
            "product_id": product_id,
            "event_name": "payment_completed",
            "event_timestamp": "2026-12-15T10:00:00Z",
            "user_id": "buyer-b",
            "session_id": "b-1",
        },
    ]
    assert client.post("/api/v1/events/batch", json={"events": events}).status_code == 200

    response = client.post(
        "/api/v1/analytics/cohorts",
        json={
            "start_at": "2026-12-07T00:00:00Z",
            "end_at": "2026-12-22T00:00:00Z",
            "product_id": product_id,
            "cohort_periods": 2,
            "cohort_definition": "first_purchase",
        },
    )
    assert response.status_code == 200
    assert response.json()["cohort_definition"] == "first_purchase_week"
    cohorts = {row["cohort_week"][:10]: row for row in response.json()["cohorts"]}
    assert cohorts["2026-12-07"]["users"] == 1
    assert cohorts["2026-12-07"]["periods"][1]["active_users"] == 1
    assert cohorts["2026-12-14"]["users"] == 1
