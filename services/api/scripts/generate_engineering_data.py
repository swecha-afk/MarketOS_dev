import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.database import SessionLocal
from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Product,
    ProductFeature,
    PullRequest,
    PullRequestFeature,
    PullRequestStatus,
    Release,
    ReleaseFeature,
    ReleasePullRequest,
    ReleaseStatus,
    Workspace,
)
from app.services.synthetic_engineering import iter_shop_ease_engineering


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic ShopEase release engineering data.")
    parser.add_argument("--workspace-slug", default="shopease")
    args = parser.parse_args()

    with SessionLocal() as db:
        workspace = db.scalar(select(Workspace).where(Workspace.slug == args.workspace_slug))
        if workspace is None:
            raise SystemExit("Create or seed the ShopEase workspace first")
        product = db.scalar(
            select(Product).where(
                Product.workspace_id == workspace.id,
                Product.slug == "store",
            )
        )
        if product is None:
            raise SystemExit("Create or seed the ShopEase Store product first")

        data = iter_shop_ease_engineering(
            workspace_id=workspace.id,
            product_id=product.id,
            now=datetime.now(timezone.utc),
        )

        feature_ids = {}
        for item in data["features"]:
            existing = db.scalar(
                select(ProductFeature).where(
                    ProductFeature.workspace_id == workspace.id,
                    ProductFeature.product_id == product.id,
                    ProductFeature.key == item["key"],
                )
            )
            if existing is None:
                existing = ProductFeature(
                    id=item["id"],
                    workspace_id=workspace.id,
                    product_id=product.id,
                    key=item["key"],
                    name=item["name"],
                    description=item["description"],
                    area=item["area"],
                    owner=item["owner"],
                    affected_platforms=item["affected_platforms"],
                )
                db.add(existing)
                db.flush()
            feature_ids[item["key"]] = existing.id

        pr_ids = {}
        pr_generated_ids = {}
        for item in data["pull_requests"]:
            existing = db.scalar(
                select(PullRequest).where(
                    PullRequest.workspace_id == workspace.id,
                    PullRequest.product_id == product.id,
                    PullRequest.number == item["number"],
                )
            )
            if existing is None:
                existing = PullRequest(
                    id=item["id"],
                    workspace_id=workspace.id,
                    product_id=product.id,
                    number=item["number"],
                    title=item["title"],
                    description=item["description"],
                    status=PullRequestStatus.merged,
                    author=item["author"],
                    labels=item["labels"],
                    affected_platforms=item["affected_platforms"],
                    created_at=item["created_at"],
                    merged_at=item["merged_at"],
                )
                db.add(existing)
                db.flush()
            pr_ids[item["number"]] = existing.id
            pr_generated_ids[item["id"]] = existing.id

        for link in data["pr_feature_links"]:
            pr_id = pr_ids[link["pull_request_number"]]
            feature_id = feature_ids[link["feature_key"]]
            if db.scalar(
                select(PullRequestFeature.id).where(
                    PullRequestFeature.pull_request_id == pr_id,
                    PullRequestFeature.feature_id == feature_id,
                )
            ) is None:
                db.add(PullRequestFeature(
                    pull_request_id=pr_id,
                    feature_id=feature_id,
                    affected_platforms=link["affected_platforms"],
                ))

        release_ids = {}
        for item in data["releases"]:
            existing = db.scalar(
                select(Release).where(
                    Release.workspace_id == workspace.id,
                    Release.product_id == product.id,
                    Release.version == item["version"],
                )
            )
            if existing is None:
                existing = Release(
                    id=item["id"],
                    workspace_id=workspace.id,
                    product_id=product.id,
                    name=item["name"],
                    version=item["version"],
                    description=item["description"],
                    status=ReleaseStatus(item["status"]),
                    released_at=item["released_at"],
                )
                db.add(existing)
                db.flush()
            release_ids[item["id"]] = existing.id

        for link in data["release_pr_links"]:
            release_id = release_ids[link["release_id"]]
            pull_request_id = pr_generated_ids[link["pull_request_id"]]
            if db.scalar(
                select(ReleasePullRequest.id).where(
                    ReleasePullRequest.release_id == release_id,
                    ReleasePullRequest.pull_request_id == pull_request_id,
                )
            ) is None:
                db.add(ReleasePullRequest(
                    release_id=release_id,
                    pull_request_id=pull_request_id,
                ))

        for link in data["release_feature_links"]:
            release_id = release_ids[link["release_id"]]
            if db.scalar(
                select(ReleaseFeature.id).where(
                    ReleaseFeature.release_id == release_id,
                    ReleaseFeature.feature_id == link["feature_id"],
                )
            ) is None:
                db.add(ReleaseFeature(
                    release_id=release_id,
                    feature_id=feature_ids_by_generated_id(link["feature_id"], data["features"], feature_ids),
                    affected_platforms=link["affected_platforms"],
                    change_summary=link["change_summary"],
                ))

        for item in data["deployments"]:
            release_id = release_ids[item["release_id"]]
            if db.scalar(
                select(Deployment.id).where(
                    Deployment.release_id == release_id,
                    Deployment.environment == DeploymentEnvironment(item["environment"]),
                    Deployment.deployed_at == item["deployed_at"],
                )
            ) is None:
                db.add(Deployment(
                    release_id=release_id,
                    environment=DeploymentEnvironment(item["environment"]),
                    status=DeploymentStatus(item["status"]),
                    deployed_at=item["deployed_at"],
                ))
        db.commit()

    print("Generated 50 features, 200 pull requests, 30 releases, and deployment history.")


def feature_ids_by_generated_id(generated_id: str, features: list, feature_ids: dict) -> str:
    feature = next(item for item in features if item["id"] == generated_id)
    return feature_ids[feature["key"]]


if __name__ == "__main__":
    main()
