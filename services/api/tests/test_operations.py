import hashlib
import hmac
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import rate_limit
from app.config import get_settings
from app.services.github_sync import GitHubSyncError, sync_repository
from tests.helpers import database, product, register


def test_api_keys_ingest_only_and_can_be_revoked(client):
    headers = register(client)
    product_id = product(client, headers)
    created = client.post("/api/v1/api-keys", headers=headers, json={"name": "Server"}).json()
    key = {"X-MarketOS-Key": created["key"]}
    event = {"product_id": product_id, "event_name": "opened", "event_timestamp": "2026-01-01T00:00:00Z", "user_id": "u", "session_id": "s"}
    assert client.post("/api/v1/events", headers=key, json=event).status_code == 201
    voice = {"feedback_id": "f1", "source": "survey", "text": "Great", "submitted_at": "2026-01-01T00:00:00Z"}
    assert client.post(f"/api/v1/feedback?product_id={product_id}", headers=key, json=voice).status_code == 201
    # A key can't read or administer anything.
    assert client.get("/api/v1/events", headers=key).status_code == 401
    assert client.get("/api/v1/api-keys", headers=key).status_code == 401

    listed = client.get("/api/v1/api-keys", headers=headers).json()
    assert listed[0]["last_used_at"] and "key" not in listed[0] and "key_hash" not in listed[0]
    other = register(client, "other@example.com", "Other")
    assert client.delete(f"/api/v1/api-keys/{created['id']}", headers=other).status_code == 404
    assert client.post("/api/v1/events", headers=key, json={**event, "product_id": product(client, other)}).status_code == 404
    assert client.delete(f"/api/v1/api-keys/{created['id']}", headers=headers).status_code == 204
    assert client.post("/api/v1/events", headers=key, json=event).status_code == 401
    assert client.post("/api/v1/events", headers={"X-MarketOS-Key": "mk_wrong"}, json=event).status_code == 401

    log = client.get("/api/v1/audit-log", headers=headers).json()
    assert {"api_key.create", "api_key.revoke"} <= {item["action"] for item in log}
    assert created["key"] not in json.dumps(log)
    assert client.get("/api/v1/audit-log", headers=other).json() == []


def test_csv_import_reports_bad_rows_and_is_repeatable(client):
    headers = register(client)
    product_id = product(client, headers)
    content = ("event_name,event_timestamp,user_id,session_id,operating_system,coupon\n"
               "opened,2026-01-01 10:00:00,u1,s1,Android,SAVE\nopened,2026-01-01 10:00:00,u1,s1,Android,SAVE\nopened,not a date,u2,s2,iOS,\nopened,2026-01-01,,s3,iOS,\n")
    url = f"/api/v1/imports/csv?product_id={product_id}"
    first = client.post(url, headers=headers, json={"kind": "events", "content": content}).json()
    assert (first["rows"], first["inserted"], first["rejected"]) == (4, 2, 2)
    assert first["errors"][0].startswith("Line 4: event_timestamp")
    second = client.post(url, headers=headers, json={"kind": "events", "content": content}).json()
    assert second["inserted"] == 0 and second["duplicates"] == 2
    stored = client.get("/api/v1/events", headers=headers).json()["items"][0]
    assert stored["properties"] == {"coupon": "SAVE"} and stored["event_timestamp"].startswith("2026-01-01T10:00:00")

    voice = client.post(url, headers=headers, json={"kind": "feedback", "content": "text,submitted_at\nIt is broken,2026-01-02\n"}).json()
    assert voice["inserted"] == 1
    missing = client.post(url, headers=headers, json={"kind": "events", "content": "a,b\n1,2\n"})
    assert missing.status_code == 422 and "event_name" in missing.json()["detail"]


RELEASES = [
    {"tag_name": "v1.1", "name": "Second", "body": "", "draft": False, "prerelease": False, "published_at": "2026-02-01T00:00:00Z"},
    {"tag_name": "v1.0", "name": "First", "body": "", "draft": False, "prerelease": False, "published_at": "2026-01-01T00:00:00Z"},
    {"tag_name": "v2.0-rc", "name": "RC", "body": "", "draft": False, "prerelease": True, "published_at": "2026-03-01T00:00:00Z"},
]
PULLS = [
    {"number": 7, "title": "Change checkout", "body": None, "created_at": "2026-01-10T00:00:00Z", "merged_at": "2026-01-20T00:00:00Z", "user": {"login": "sam"}, "labels": []},
    {"number": 8, "title": "Abandoned", "body": None, "created_at": "2026-01-10T00:00:00Z", "merged_at": None, "user": None, "labels": []},
]


def github(status=200):
    def handler(request):
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(status, json=RELEASES if "releases" in request.url.path else PULLS)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_github_sync_adds_releases_and_links_pull_requests(client):
    from app.models import Product

    headers = register(client)
    product_id = product(client, headers)
    with database(client) as db:
        arguments = dict(workspace_id=db.get(Product, product_id).workspace_id, product_id=product_id, repository="a/b", token="tok")
        assert sync_repository(db, **arguments, client=github()) == (2, 1)
        db.commit()
        assert sync_repository(db, **arguments, client=github()) == (0, 0)
        with pytest.raises(GitHubSyncError, match="no such repository"):
            sync_repository(db, **arguments, client=github(404))
    releases = client.get(f"/api/v1/releases?product_id={product_id}", headers=headers).json()
    releases = releases["items"] if isinstance(releases, dict) else releases
    second = next(item for item in releases if item["version"] == "v1.1")
    detail = client.get(f"/api/v1/releases/{second['id']}", headers=headers).json()
    assert [pull["number"] for pull in detail["pull_requests"]] == [7]
    bad = client.post(f"/api/v1/integrations/github/sync?product_id={product_id}", headers=headers, json={"repository": "../../user"})
    assert bad.status_code == 422


def test_github_webhook_requires_a_valid_signature(client):
    headers = register(client)
    product_id = product(client, headers)
    settings = client.get(f"/api/v1/integrations/github/webhook/{product_id}", headers=headers).json()
    body = json.dumps({"action": "published", "release": RELEASES[0]}).encode()

    def send(secret, content=body, event="release"):
        signature = "sha256=" + hmac.new(secret.encode(), content, hashlib.sha256).hexdigest()
        return client.post(settings["path"], content=content, headers={"X-GitHub-Event": event, "X-Hub-Signature-256": signature})

    assert send("wrong").status_code == 401
    assert client.post(settings["path"], content=body, headers={"X-GitHub-Event": "release"}).status_code == 401
    assert send(settings["secret"]).json()["result"] == "Release added."
    assert send(settings["secret"]).json()["result"] == "Release already recorded."
    deployed = {"deployment": {"environment": "production", "ref": "v1.1", "sha": "a" * 40},
                "deployment_status": {"state": "success", "created_at": "2026-02-02T00:00:00Z"}}
    assert send(settings["secret"], json.dumps(deployed).encode(), "deployment_status").json()["result"] == "Deployment added."
    assert send(settings["secret"], b"{}", "release").json()["result"].startswith("Ignored")
    assert send(settings["secret"], b'{"action":"published"}').status_code == 422
    other = register(client, "other@example.com", "Other")
    assert client.get(settings["path"], headers=other).status_code == 404


def test_rate_limit_counts_per_window(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    monkeypatch.setattr(rate_limit, "_redis_retry_at", float("inf"))
    monkeypatch.setattr(rate_limit, "_counters", {})
    monkeypatch.setattr(rate_limit.time, "time", lambda: 1_000_000)
    replies = [client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "wrong-password"}) for _ in range(21)]
    assert [reply.status_code for reply in replies] == [401] * 20 + [429]
    assert int(replies[-1].headers["retry-after"]) > 0


def test_demo_session_is_off_by_default_and_isolated_when_on(client, monkeypatch):
    assert client.post("/api/v1/demo/session").status_code == 404
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    assert client.get("/api/v1/config").json()["demo_mode"] is True
    first = client.post("/api/v1/demo/session")
    assert first.status_code == 201 and "access_token" not in first.json()
    assert [item["slug"] for item in client.get("/api/v1/products").json()] == ["shopease"]
    first_product = client.get("/api/v1/products").json()[0]["id"]
    client.cookies.clear()
    client.post("/api/v1/demo/session")
    assert client.get("/api/v1/overview", params={"product_id": first_product}).status_code == 404


def test_security_headers_and_readiness(client):
    reply = client.get("/api/v1/ready")
    assert reply.json()["database"] == "connected"
    assert reply.headers["x-content-type-options"] == "nosniff" and "default-src 'self'" in reply.headers["content-security-policy"]


def test_web_app_is_served_without_exposing_other_files(tmp_path):
    from app.main import serve_web_app

    (tmp_path / "secret.txt").write_text("secret")
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>MarketOS</title>")
    (dist / "favicon.svg").write_text("<svg/>")
    application = FastAPI()
    serve_web_app(application, str(dist))
    with TestClient(application) as web:
        assert "MarketOS" in web.get("/history").text
        assert web.get("/favicon.svg").text == "<svg/>"
        assert "secret" not in web.get("/%2e%2e/secret.txt").text
        assert web.get("/api/v1/nothing").status_code == 404
