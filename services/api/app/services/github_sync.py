"""Bring releases and merged pull requests in from GitHub, by request or signed webhook."""

import hashlib
import hmac
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    PullRequest,
    PullRequestStatus,
    Release,
    ReleasePullRequest,
    ReleaseStatus,
)

API = "https://api.github.com"


class GitHubSyncError(RuntimeError):
    pass


def webhook_secret(product_id: str) -> str:
    """A per-product signing secret derived from the server secret, so no secret is stored."""
    return hmac.new(get_settings().jwt_secret.encode(), f"github-webhook:{product_id}".encode(), hashlib.sha256).hexdigest()


def signature_is_valid(product_id: str, body: bytes, signature: Optional[str]) -> bool:
    expected = "sha256=" + hmac.new(webhook_secret(product_id).encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), (signature or "").encode())


def _time(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc) if value else None


def save_release(db: Session, workspace_id: str, product_id: str, item: dict[str, Any]) -> Optional[Release]:
    """Add a published release, not a draft or prerelease. Existing versions are left as they are."""
    published = _time(item.get("published_at"))
    if item.get("draft") or item.get("prerelease") or published is None:
        return None
    version = str(item["tag_name"])[:100]
    if db.scalar(select(Release.id).where(Release.workspace_id == workspace_id, Release.product_id == product_id, Release.version == version)):
        return None
    release = Release(
        workspace_id=workspace_id, product_id=product_id, version=version, name=(item.get("name") or version)[:200],
        description=(item.get("body") or "")[:4000], status=ReleaseStatus.deployed, released_at=published,
    )
    db.add(release)
    db.flush()
    # GitHub records publication, not rollout. A deployment webhook gives the true time.
    db.add(Deployment(release_id=release.id, environment=DeploymentEnvironment.production,
                      status=DeploymentStatus.succeeded, deployed_at=published))
    return release


def save_pull_request(db: Session, workspace_id: str, product_id: str, item: dict[str, Any]) -> Optional[PullRequest]:
    merged = _time(item.get("merged_at"))
    if merged is None or db.scalar(select(PullRequest.id).where(
            PullRequest.workspace_id == workspace_id, PullRequest.product_id == product_id, PullRequest.number == item["number"])):
        return None
    pull = PullRequest(
        workspace_id=workspace_id, product_id=product_id, number=item["number"], title=item["title"][:300],
        description=(item.get("body") or "")[:4000], status=PullRequestStatus.merged, author=(item.get("user") or {}).get("login"),
        labels=[label["name"] for label in item.get("labels", [])][:50], affected_platforms=[], created_at=_time(item["created_at"]), merged_at=merged,
    )
    db.add(pull)
    db.flush()
    return pull


def link_pull_requests(db: Session, workspace_id: str, product_id: str) -> None:
    """Attach each unlinked merged pull request to the first release published after it."""
    releases = db.scalars(select(Release).where(
        Release.workspace_id == workspace_id, Release.product_id == product_id, Release.status == ReleaseStatus.deployed,
    ).order_by(Release.released_at)).all()
    linked = select(ReleasePullRequest.pull_request_id)
    for pull in db.scalars(select(PullRequest).where(
            PullRequest.workspace_id == workspace_id, PullRequest.product_id == product_id,
            PullRequest.merged_at.is_not(None), PullRequest.id.not_in(linked))).all():
        release = next((r for r in releases if r.released_at.replace(tzinfo=None) >= pull.merged_at.replace(tzinfo=None)), None)
        if release:
            db.add(ReleasePullRequest(release_id=release.id, pull_request_id=pull.id))
    db.flush()


def sync_repository(
    db: Session, *, workspace_id: str, product_id: str, repository: str, token: Optional[str], client: Optional[httpx.Client] = None
) -> tuple[int, int]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    http = client or httpx.Client(timeout=15)

    def fetch(path: str) -> list[dict[str, Any]]:
        try:
            reply = http.get(f"{API}/repos/{repository}/{path}", headers=headers)
        except httpx.HTTPError as exc:
            raise GitHubSyncError("GitHub could not be reached.") from exc
        if reply.status_code == 404:
            raise GitHubSyncError("GitHub has no such repository, or it is private. Private repositories need an access token.")
        if reply.status_code in (401, 403, 429):
            raise GitHubSyncError("GitHub refused the request. Check the access token, or wait if the rate limit was reached.")
        if reply.status_code != 200:
            raise GitHubSyncError(f"GitHub answered with status {reply.status_code}.")
        return reply.json()

    try:
        found_releases = fetch("releases?per_page=100")
        found_pulls = fetch("pulls?state=closed&sort=updated&direction=desc&per_page=100")
    finally:
        if client is None:
            http.close()
    releases = sum(save_release(db, workspace_id, product_id, item) is not None for item in found_releases)
    pulls = sum(save_pull_request(db, workspace_id, product_id, item) is not None for item in found_pulls)
    link_pull_requests(db, workspace_id, product_id)
    return releases, pulls


def apply_webhook(db: Session, *, workspace_id: str, product_id: str, event: str, payload: dict[str, Any]) -> str:
    if event == "ping":
        return "Webhook connected."
    if event == "release" and payload.get("action") in ("published", "released"):
        added = save_release(db, workspace_id, product_id, payload["release"])
        link_pull_requests(db, workspace_id, product_id)
        return "Release added." if added else "Release already recorded."
    if event == "pull_request" and payload.get("action") == "closed":
        return "Pull request added." if save_pull_request(db, workspace_id, product_id, payload["pull_request"]) else "Nothing to add."
    if event == "deployment_status":
        deployment, status = payload["deployment"], payload["deployment_status"]
        environment = {"production": DeploymentEnvironment.production, "staging": DeploymentEnvironment.staging}.get(
            str(deployment.get("environment", "")).lower())
        release = db.scalar(select(Release).where(
            Release.workspace_id == workspace_id, Release.product_id == product_id, Release.version == str(deployment.get("ref"))))
        if environment is None or release is None or status.get("state") not in ("success", "failure"):
            return "Ignored: it isn't a finished staging or production deployment of a known release."
        at = _time(status["created_at"])
        exists = db.scalar(select(Deployment.id).where(
            Deployment.release_id == release.id, Deployment.environment == environment, Deployment.deployed_at == at))
        if not exists:
            db.add(Deployment(
                release_id=release.id, environment=environment, deployed_at=at, commit_sha=deployment.get("sha"),
                status=DeploymentStatus.succeeded if status["state"] == "success" else DeploymentStatus.failed))
        return "Deployment added."
    return "Ignored: this event type isn't used."
