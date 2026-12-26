from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

import app.main as app_main
from app.models import AuthSession


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "redis" in response.json()


def test_csrf_endpoint_issues_a_signed_http_only_cookie(client):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    token = response.json()["csrf_token"]
    assert token == response.cookies.get("marketos_csrf_token")
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=lax" in response.headers["set-cookie"].lower()


def test_register_login_and_me(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "analyst@shopease.demo",
            "full_name": "Demo Analyst",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    assert registration.status_code == 201
    payload = registration.json()
    assert payload["workspace"]["name"] == "ShopEase"

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "analyst@shopease.demo", "password": "password123"},
        headers={"X-MarketOS-CSRF-Token": registration.json()["csrf_token"]},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "analyst@shopease.demo"


def test_cookie_auth_and_logout(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cookie@shopease.demo",
            "full_name": "Cookie User",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    assert registration.status_code == 201
    cookie = registration.cookies.get("marketos_access_token")
    assert cookie
    assert "httponly" in registration.headers["set-cookie"].lower()
    assert "samesite=lax" in registration.headers["set-cookie"].lower()
    csrf_token = registration.json()["csrf_token"]
    assert csrf_token
    assert client.cookies.get("marketos_csrf_token") == csrf_token

    current_user = client.get("/api/v1/auth/me")
    assert current_user.status_code == 200
    assert current_user.json()["email"] == "cookie@shopease.demo"

    denied_logout = client.post("/api/v1/auth/logout")
    assert denied_logout.status_code == 403

    logout = client.post(
        "/api/v1/auth/logout",
        headers={"X-MarketOS-CSRF-Token": csrf_token},
    )
    assert logout.status_code == 204
    assert "marketos_access_token=" in logout.headers["set-cookie"]
    assert "marketos_csrf_token=" in logout.headers["set-cookie"]
    assert client.get("/api/v1/auth/me").status_code == 401


def test_cookie_authenticated_mutations_require_a_valid_csrf_token(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "csrf@shopease.demo",
            "full_name": "CSRF User",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    assert registration.status_code == 201
    csrf_token = registration.json()["csrf_token"]

    product_payload = {"name": "ShopEase Store", "slug": "store"}
    assert client.post("/api/v1/products", json=product_payload).status_code == 403
    assert client.post(
        "/api/v1/products",
        json=product_payload,
        headers={"X-MarketOS-CSRF-Token": "invalid"},
    ).status_code == 403
    client.cookies.set("marketos_csrf_token", "forged.invalid-signature")
    assert client.post(
        "/api/v1/products",
        json=product_payload,
        headers={"X-MarketOS-CSRF-Token": "forged.invalid-signature"},
    ).status_code == 403
    client.cookies.set("marketos_csrf_token", csrf_token)
    assert client.post(
        "/api/v1/products",
        json=product_payload,
        headers={"X-MarketOS-CSRF-Token": csrf_token},
    ).status_code == 201


def test_bearer_authenticated_mutations_do_not_require_csrf(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bearer@shopease.demo",
            "full_name": "Bearer User",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    token = registration.json()["access_token"]

    response = client.post(
        "/api/v1/products",
        json={"name": "ShopEase Store", "slug": "store"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201


def test_bearer_logout_revokes_the_jwt_session(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "revocable@shopease.demo",
            "full_name": "Revocable User",
            "password": "password123",
            "workspace_name": "Revocable Shop",
        },
    )
    token = registration.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    logout = client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_invalid_cookie_is_rejected(client):
    client.cookies.set("marketos_access_token", "invalid-token")
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401


def test_expired_cookie_session_clears_the_access_cookie(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "expired-cookie@shopease.demo",
            "full_name": "Expired Cookie User",
            "password": "password123",
            "workspace_name": "ShopEase",
        },
    )
    assert registration.status_code == 201
    user_id = registration.json()["user"]["id"]

    with Session(app_main.engine) as db:
        auth_session = db.scalar(select(AuthSession).where(AuthSession.user_id == user_id))
        assert auth_session is not None
        auth_session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert "marketos_access_token=" in response.headers["set-cookie"]
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert client.cookies.get("marketos_access_token") is None


def test_cookie_auth_mode_does_not_expose_jwt_in_json(client):
    response = client.post(
        "/api/v1/auth/register",
        headers={"X-MarketOS-Cookie-Auth": "true"},
        json={
            "email": "private-token@shopease.demo",
            "full_name": "Cookie Session User",
            "password": "password123",
            "workspace_name": "Private Session",
        },
    )
    assert response.status_code == 201
    assert "access_token" not in response.json()
    assert response.cookies.get("marketos_access_token")
    assert response.json()["csrf_token"] == response.cookies.get("marketos_csrf_token")
