import re

from tests.helpers import database, register, seed

DEMO_QUESTION = "Why did checkout conversion decrease among first-time Android users after the latest release?"


def test_demo_question_returns_a_complete_cited_report(client):
    headers = register(client)
    product_id = seed(client, headers)
    reply = client.post("/api/v1/investigations/run", headers=headers, json={"product_id": product_id, "question": DEMO_QUESTION})
    assert reply.status_code == 200, reply.text
    report = reply.json()

    assert report["status"] == "completed"
    assert "fell" in report["headline"] and "2.9.0" in report["headline"]
    assert report["sufficiency"]["level"] == "sufficient"
    verdicts = {item["kind"]: item["verdict"] for item in report["hypotheses"]}
    assert verdicts["release_change"] == "supported"
    assert verdicts["funnel_step"] == "supported"
    assert verdicts["existing_trend"] == "contradicted"
    assert verdicts["tracking_gap"] == "contradicted"
    assert all(item["causal_status"] == "association_only" for item in report["hypotheses"])

    evidence_ids = [item["id"] for item in report["evidence"]]
    assert len(evidence_ids) == len(set(evidence_ids))
    assert report["claims"]
    for claim in report["claims"]:
        assert claim["supported"] and claim["evidence_ids"] and set(claim["evidence_ids"]) <= set(evidence_ids)
    for hypothesis in report["hypotheses"]:
        for check in hypothesis["checks"]:
            assert set(check["evidence_ids"]) <= set(evidence_ids)
    assert report["citations"] and all(item["is_synthetic"] for item in report["citations"])
    assert [step["node"] for step in report["trace"]][:2] == ["interpret", "validate_and_measure"]
    assert any("observational" in item for item in report["limitations"])

    # Saved, searchable, repeatable, reviewable.
    page = client.get("/api/v1/investigations", headers=headers, params={"search": "android"}).json()
    assert page["total"] == 1 and page["items"][0]["headline"] == report["headline"]
    stored = client.get(f"/api/v1/investigations/{report['id']}", headers=headers).json()
    assert stored["claims"] == report["claims"]
    again = client.post(f"/api/v1/investigations/{report['id']}/rerun", headers=headers)
    assert again.status_code == 200 and again.json()["id"] != report["id"]
    assert client.patch(f"/api/v1/investigations/{report['id']}", headers=headers, json={"rating": "useful"}).json()["rating"] == "useful"
    assert client.patch(f"/api/v1/investigations/{report['id']}", headers=headers, json={"rating": "amazing"}).status_code == 422
    checkpoints = client.get(f"/api/v1/investigations/{report['id']}/checkpoints", headers=headers).json()
    assert len(checkpoints) == len(report["trace"])

    # Another workspace can't see, change or delete it.
    other = register(client, "other@example.com", "Other")
    for method, path in [("GET", ""), ("PATCH", ""), ("DELETE", ""), ("GET", "/checkpoints"), ("POST", "/rerun")]:
        body = {"json": {"rating": "useful"}} if method == "PATCH" else {}
        assert client.request(method, f"/api/v1/investigations/{report['id']}{path}", headers=other, **body).status_code == 404
    assert client.get("/api/v1/investigations", headers=other).json()["total"] == 0

    assert client.delete(f"/api/v1/investigations/{report['id']}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/investigations/{report['id']}", headers=headers).status_code == 404


def test_overview_search_and_quality_on_sample_data(client):
    headers = register(client)
    product_id = seed(client, headers)
    assert client.post("/api/v1/demo/seed", headers=headers).status_code == 409

    overview = client.get("/api/v1/overview", headers=headers, params={"product_id": product_id}).json()
    assert overview["has_data"] and len(overview["daily"]) == 30
    assert {item["key"] for item in overview["metrics"]} == {"active_users", "checkout_conversion", "payment_failure_rate", "negative_feedback"}
    titles = " ".join(item["title"] for item in overview["findings"])
    assert "2.9.0" in titles and "Payment failures spiked" in titles

    # Shares no content word with the feedback except by meaning.
    hits = client.get("/api/v1/feedback/search", headers=headers, params={"product_id": product_id, "q": "credit card rejected"}).json()
    assert re.search(r"card|payment", hits[0]["feedback"]["text"], re.I)
    assert all(0 <= hit["score"] <= 1 for hit in hits)

    quality = client.post("/api/v1/quality/run", headers=headers, params={"product_id": product_id}).json()["summary"]
    assert quality["intent_accuracy"] >= 0.95 and quality["answer_accuracy"] >= 0.85
    assert quality["citation_coverage"] == 1 and quality["unsupported_claim_rate"] == 0
    # The evaluation must not leave investigations behind.
    assert client.get("/api/v1/investigations", headers=headers).json()["total"] == 0


def test_overview_of_an_empty_product(client):
    from tests.helpers import product

    headers = register(client)
    product_id = product(client, headers)
    assert client.get("/api/v1/overview", headers=headers, params={"product_id": product_id}).json()["has_data"] is False
    other = register(client, "other@example.com", "Other")
    assert client.get("/api/v1/overview", headers=other, params={"product_id": product_id}).status_code == 404


def test_viewers_can_investigate_but_not_write(client):
    from app.models import User, WorkspaceMember, WorkspaceRole

    headers = register(client)
    product_id = seed(client, headers)
    with database(client) as db:
        user = db.query(User).filter_by(email="owner@example.com").one()
        db.query(WorkspaceMember).filter_by(user_id=user.id).one().role = WorkspaceRole.viewer
        db.commit()
    assert client.post("/api/v1/products", headers=headers, json={"name": "New", "slug": "new"}).status_code == 403
    event = {"product_id": product_id, "event_name": "x", "event_timestamp": "2026-01-01T00:00:00Z", "user_id": "u", "session_id": "s"}
    assert client.post("/api/v1/events", headers=headers, json=event).status_code == 403
    assert client.post("/api/v1/events/batch", headers=headers, json={"events": [event]}).status_code == 403
    assert client.post("/api/v1/api-keys", headers=headers, json={"name": "k"}).status_code == 403
    run = client.post("/api/v1/investigations/run", headers=headers, json={"product_id": product_id, "question": "What is our checkout conversion?"})
    assert run.status_code == 200 and run.json()["claims"]
    assert client.delete(f"/api/v1/investigations/{run.json()['id']}", headers=headers).status_code == 403


def test_retention_headline_matches_the_cohorts(client):
    headers = register(client)
    product_id = seed(client, headers)
    report = client.post("/api/v1/investigations/run", headers=headers, json={
        "product_id": product_id, "question": "What is weekly retention by registration cohort?",
    }).json()
    assert report["status"] == "completed", report
    cohorts = next(item for item in report["evidence"] if item["source"] == "cohorts")["value"]["cohorts"]
    first_week = [(row["users"], period["active_users"]) for row in cohorts for period in row["periods"]
                  if period["period_index"] == 1 and period["complete"]]
    users, returned = sum(size for size, _ in first_week), sum(active for _, active in first_week)
    assert users > 0
    assert f"({returned:,} of {users:,})" in report["headline"]
    assert "came back the week after" in report["headline"]


def test_group_difference_test_counts_as_evidence(client):
    headers = register(client)
    product_id = seed(client, headers)
    report = client.post("/api/v1/investigations/run", headers=headers, json={
        "product_id": product_id, "question": "What is checkout conversion by operating system?",
    }).json()
    test = next(item for item in report["evidence"] if item["metric"] == "segment_difference")
    assert test["status"] == "observed" and test["value"]["groups_compared"] >= 2
