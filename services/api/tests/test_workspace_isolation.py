from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app.deps import require_workspace_editor
from app.models import User, Workspace, WorkspaceMember, WorkspaceRole
from app.main import app
import app.main as app_main


def test_user_cannot_read_or_modify_another_workspace(client):
    first = client.post(
        "/api/v1/auth/register",
        json={
            "email": "workspace-a@shopease.demo",
            "full_name": "Workspace A",
            "password": "password123",
            "workspace_name": "Workspace A",
        },
    )
    assert first.status_code == 201
    first_token = first.json()["access_token"]
    first_headers = {"Authorization": f"Bearer {first_token}"}
    first_product = client.post(
        "/api/v1/products",
        json={"name": "A Store", "slug": "a-store"},
        headers=first_headers,
    )
    assert first_product.status_code == 201

    with TestClient(app) as second_client:
        second = second_client.post(
            "/api/v1/auth/register",
            json={
                "email": "workspace-b@shopease.demo",
                "full_name": "Workspace B",
                "password": "password123",
                "workspace_name": "Workspace B",
            },
        )
        assert second.status_code == 201
        second_token = second.json()["access_token"]
        second_headers = {"Authorization": f"Bearer {second_token}"}
        cross_product = second_client.get("/api/v1/products", headers=second_headers)
        assert cross_product.status_code == 200
        assert cross_product.json() == []

        cross_event = second_client.post(
            "/api/v1/events",
            headers=second_headers,
            json={
                "product_id": first_product.json()["id"],
                "event_name": "app_opened",
                "event_timestamp": "2026-12-23T10:00:00Z",
                "user_id": "cross-workspace-user",
                "session_id": "cross-workspace-session",
            },
        )
        assert cross_event.status_code == 404

        cross_release = second_client.post(
            "/api/v1/releases",
            headers=second_headers,
            params={"product_id": first_product.json()["id"]},
            json={
                "name": "Cross workspace release",
                "version": "9.9.9",
                "released_at": "2026-12-23T10:00:00Z",
            },
        )
        assert cross_release.status_code == 404


def test_viewer_role_cannot_mutate_and_owner_can_mutate(client):
    with Session(app_main.engine) as db:
        workspace = Workspace(id="workspace-1", name="A", slug="a")
        owner = User(id="owner", email="owner@example.com", full_name="Owner", password_hash="hash")
        viewer = User(id="viewer", email="viewer@example.com", full_name="Viewer", password_hash="hash")
        db.add_all([
            workspace,
            owner,
            viewer,
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.owner),
            WorkspaceMember(workspace_id=workspace.id, user_id=viewer.id, role=WorkspaceRole.viewer),
        ])
        db.commit()

        try:
            require_workspace_editor(user=viewer, db=db)
            assert False, "Viewer must be rejected"
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 403

        assert require_workspace_editor(user=owner, db=db).id == workspace.id
