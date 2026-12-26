from contextlib import contextmanager


def register(client, email="owner@example.com", workspace="Acme"):
    """Create an account and return bearer headers. Clears cookies so users can't mix."""
    reply = client.post("/api/v1/auth/register", json={
        "email": email, "full_name": "Test Person", "password": "correct-horse-battery", "workspace_name": workspace})
    assert reply.status_code == 201, reply.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {reply.json()['access_token']}"}


def seed(client, headers):
    reply = client.post("/api/v1/demo/seed", headers=headers)
    assert reply.status_code == 201, reply.text
    return reply.json()["product_id"]


def product(client, headers, slug="shop"):
    reply = client.post("/api/v1/products", headers=headers, json={"name": "Shop", "slug": slug})
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


@contextmanager
def database(client):
    """A session on the app's test database, closed on exit so no transaction is left open."""
    from app.database import get_db
    from app.main import app

    sessions = app.dependency_overrides[get_db]()
    try:
        yield next(sessions)
    finally:
        sessions.close()
