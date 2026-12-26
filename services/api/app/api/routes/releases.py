from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_workspace, require_workspace_editor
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
    Commit,
    PullRequestCommit,
)
from app.schemas import (
    DeploymentCreate,
    DeploymentRead,
    ProductFeatureCreate,
    ProductFeatureRead,
    PullRequestCreate,
    PullRequestFeatureMap,
    PullRequestRead,
    PullRequestReadWithMappings,
    ReleaseCreate,
    ReleaseDetail,
    ReleaseFeatureMap,
    ReleasePullRequestMap,
    ReleaseRead,
    ReleaseImpactRequest,
    ReleaseImpactResult,
    ReleaseImpactPeriod,
    CommitCreate,
    CommitRead,
    PullRequestCommitMap,
)
from app.services.funnel_analytics import funnel_counts_by_segment, sequential_funnel_counts
from app.services.statistical_analysis import two_proportion_comparison

router = APIRouter(prefix="/releases", tags=["releases"])


def ensure_product(
    product_id: str,
    workspace: Workspace,
    db: Session,
) -> Product:
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.workspace_id == workspace.id)
    )
    if product is None:
        raise HTTPException(status_code=404, detail="Product is unavailable in this workspace")
    return product


@router.post("/features", response_model=ProductFeatureRead, status_code=201)
def create_feature(
    product_id: str,
    payload: ProductFeatureCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> ProductFeature:
    ensure_product(product_id, workspace, db)
    feature = ProductFeature(
        workspace_id=workspace.id,
        product_id=product_id,
        key=payload.key.strip(),
        name=payload.name.strip(),
        description=payload.description.strip(),
        area=payload.area.strip(),
        owner=payload.owner,
        affected_platforms=payload.affected_platforms,
    )
    db.add(feature)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Feature already exists for this product") from exc
    db.refresh(feature)
    return feature


@router.get("/features", response_model=list[ProductFeatureRead])
def list_features(
    product_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[ProductFeature]:
    ensure_product(product_id, workspace, db)
    return list(
        db.scalars(
            select(ProductFeature)
            .where(ProductFeature.workspace_id == workspace.id, ProductFeature.product_id == product_id)
            .order_by(ProductFeature.area, ProductFeature.key)
            .limit(limit)
            .offset(offset)
        ).all()
    )


@router.post("/pull-requests", response_model=PullRequestRead, status_code=201)
def create_pull_request(
    product_id: str,
    payload: PullRequestCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> PullRequest:
    ensure_product(product_id, workspace, db)
    pr = PullRequest(
        workspace_id=workspace.id,
        product_id=product_id,
        number=payload.number,
        title=payload.title,
        description=payload.description,
        status=PullRequestStatus(payload.status),
        author=payload.author,
        labels=payload.labels,
        affected_platforms=payload.affected_platforms,
        created_at=payload.created_at,
        merged_at=payload.merged_at,
    )
    db.add(pr)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Pull request number already exists") from exc
    db.refresh(pr)
    return pr


@router.get("/pull-requests", response_model=list[PullRequestReadWithMappings])
def list_pull_requests(
    product_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[PullRequestReadWithMappings]:
    ensure_product(product_id, workspace, db)
    prs = list(
        db.scalars(
            select(PullRequest)
            .where(PullRequest.workspace_id == workspace.id, PullRequest.product_id == product_id)
            .order_by(PullRequest.created_at.desc(), PullRequest.number.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    results = []
    for pr in prs:
        feature_ids = db.scalars(
            select(PullRequestFeature.feature_id).where(PullRequestFeature.pull_request_id == pr.id)
        ).all()
        features = list(db.scalars(select(ProductFeature).where(ProductFeature.id.in_(feature_ids))).all()) if feature_ids else []
        results.append(PullRequestReadWithMappings.model_validate({**pr.__dict__, "features": features}))
    return results


@router.post("/pull-requests/{pull_request_id}/features", status_code=201)
def map_pull_request_feature(
    pull_request_id: str,
    payload: PullRequestFeatureMap,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> dict:
    pr = db.get(PullRequest, pull_request_id)
    if pr is None or pr.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Pull request is unavailable")
    feature = db.scalar(
        select(ProductFeature).where(
            ProductFeature.id == payload.feature_id,
            ProductFeature.workspace_id == workspace.id,
            ProductFeature.product_id == pr.product_id,
        )
    )
    if feature is None:
        raise HTTPException(status_code=404, detail="Feature is unavailable")
    mapping = PullRequestFeature(
        pull_request_id=pr.id,
        feature_id=feature.id,
        affected_platforms=payload.affected_platforms,
    )
    db.add(mapping)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Pull request is already mapped to this feature") from exc
    return {"pull_request_id": pr.id, "feature_id": feature.id}


@router.get("/pull-requests/{pull_request_id}", response_model=PullRequestReadWithMappings)
def get_pull_request(
    pull_request_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> PullRequestReadWithMappings:
    pr = db.get(PullRequest, pull_request_id)
    if pr is None or pr.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Pull request is unavailable")
    feature_ids = db.scalars(
        select(PullRequestFeature.feature_id).where(PullRequestFeature.pull_request_id == pr.id)
    ).all()
    features = list(db.scalars(select(ProductFeature).where(ProductFeature.id.in_(feature_ids))).all()) if feature_ids else []
    return PullRequestReadWithMappings.model_validate({**pr.__dict__, "features": features})


@router.get("/features/{feature_id}", response_model=ProductFeatureRead)
def get_feature(
    feature_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> ProductFeature:
    feature = db.get(ProductFeature, feature_id)
    if feature is None or feature.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Feature is unavailable")
    return feature


@router.get("/features/{feature_id}/history")
def get_feature_history(
    feature_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> dict:
    feature = db.get(ProductFeature, feature_id)
    if feature is None or feature.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Feature is unavailable")
    release_ids = db.scalars(
        select(ReleaseFeature.release_id).where(ReleaseFeature.feature_id == feature.id)
    ).all()
    releases = list(
        db.scalars(select(Release).where(Release.id.in_(release_ids)).order_by(Release.released_at.desc())).all()
    ) if release_ids else []
    pr_ids = db.scalars(
        select(PullRequestFeature.pull_request_id).where(PullRequestFeature.feature_id == feature.id)
    ).all()
    prs = list(db.scalars(select(PullRequest).where(PullRequest.id.in_(pr_ids)).order_by(PullRequest.created_at.desc())).all()) if pr_ids else []
    return {
        "feature": ProductFeatureRead.model_validate(feature),
        "releases": [ReleaseRead.model_validate(release) for release in releases],
        "pull_requests": [PullRequestRead.model_validate(pr) for pr in prs],
        "deployments": [],
    }


@router.post("/commits", response_model=CommitRead, status_code=201)
def create_commit(
    product_id: str,
    payload: CommitCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> Commit:
    ensure_product(product_id, workspace, db)
    commit = Commit(
        workspace_id=workspace.id,
        product_id=product_id,
        sha=payload.sha,
        message=payload.message,
        author=payload.author,
        committed_at=payload.committed_at,
    )
    db.add(commit)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Commit SHA already exists") from exc
    db.refresh(commit)
    return commit


@router.post("/pull-requests/{pull_request_id}/commits", status_code=201)
def map_pull_request_commit(
    pull_request_id: str,
    payload: PullRequestCommitMap,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> dict:
    pr = db.get(PullRequest, pull_request_id)
    if pr is None or pr.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Pull request is unavailable")
    commit = db.scalar(
        select(Commit).where(
            Commit.id == payload.commit_id,
            Commit.workspace_id == workspace.id,
            Commit.product_id == pr.product_id,
        )
    )
    if commit is None:
        raise HTTPException(status_code=404, detail="Commit is unavailable")
    db.add(PullRequestCommit(pull_request_id=pr.id, commit_id=commit.id))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Commit is already mapped to this pull request") from exc
    return {"pull_request_id": pr.id, "commit_id": commit.id}


@router.post("", response_model=ReleaseRead, status_code=201)
def create_release(
    product_id: str,
    payload: ReleaseCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> Release:
    ensure_product(product_id, workspace, db)
    release = Release(
        workspace_id=workspace.id,
        product_id=product_id,
        name=payload.name,
        version=payload.version,
        description=payload.description,
        status=ReleaseStatus(payload.status),
        released_at=payload.released_at,
    )
    db.add(release)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Release version already exists") from exc
    db.refresh(release)
    return release


@router.post("/{release_id}/pull-requests", status_code=201)
def map_release_pull_request(
    release_id: str,
    payload: ReleasePullRequestMap,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> dict:
    release = db.get(Release, release_id)
    if release is None or release.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Release is unavailable")
    pr = db.scalar(
        select(PullRequest).where(
            PullRequest.id == payload.pull_request_id,
            PullRequest.workspace_id == workspace.id,
            PullRequest.product_id == release.product_id,
        )
    )
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull request is unavailable")
    mapping = ReleasePullRequest(release_id=release.id, pull_request_id=pr.id)
    db.add(mapping)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Pull request is already mapped to this release") from exc
    return {"release_id": release.id, "pull_request_id": pr.id}


@router.post("/{release_id}/features", status_code=201)
def map_release_feature(
    release_id: str,
    payload: ReleaseFeatureMap,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> dict:
    release = db.get(Release, release_id)
    if release is None or release.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Release is unavailable")
    feature = db.scalar(
        select(ProductFeature).where(
            ProductFeature.id == payload.feature_id,
            ProductFeature.workspace_id == workspace.id,
            ProductFeature.product_id == release.product_id,
        )
    )
    if feature is None:
        raise HTTPException(status_code=404, detail="Feature is unavailable")
    mapping = ReleaseFeature(
        release_id=release.id,
        feature_id=feature.id,
        affected_platforms=payload.affected_platforms,
        change_summary=payload.change_summary,
    )
    db.add(mapping)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Feature is already mapped to this release") from exc
    return {"release_id": release.id, "feature_id": feature.id}


@router.post("/{release_id}/deployments", response_model=DeploymentRead, status_code=201)
def create_deployment(
    release_id: str,
    payload: DeploymentCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> Deployment:
    release = db.get(Release, release_id)
    if release is None or release.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Release is unavailable")
    deployment = Deployment(
        release_id=release.id,
        environment=DeploymentEnvironment(payload.environment),
        status=DeploymentStatus(payload.status),
        deployed_at=payload.deployed_at,
        commit_sha=payload.commit_sha,
    )
    db.add(deployment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Deployment already exists at this time") from exc
    db.refresh(deployment)
    return deployment


@router.get("", response_model=list[ReleaseRead])
def list_releases(
    product_id: str,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    environment: Optional[str] = Query(default=None, pattern=r"^(development|staging|production)$"),
    status_filter: Optional[str] = Query(default=None, alias="status", pattern=r"^(planned|in_progress|deployed|cancelled)$"),
    feature_id: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[Release]:
    ensure_product(product_id, workspace, db)
    filters = [Release.workspace_id == workspace.id, Release.product_id == product_id]
    if start_at:
        filters.append(Release.released_at >= start_at)
    if end_at:
        filters.append(Release.released_at <= end_at)
    if status_filter:
        filters.append(Release.status == ReleaseStatus(status_filter))
    if feature_id:
        filters.append(
            Release.id.in_(
                select(ReleaseFeature.release_id).where(ReleaseFeature.feature_id == feature_id)
            )
        )
    if environment:
        filters.append(
            Release.id.in_(
                select(Deployment.release_id).where(
                    Deployment.environment == DeploymentEnvironment(environment)
                )
            )
        )
    return list(
        db.scalars(
            select(Release)
            .where(*filters)
            .order_by(Release.released_at.desc(), Release.id)
            .limit(limit)
            .offset(offset)
        ).all()
    )


@router.post("/{release_id}/impact", response_model=ReleaseImpactResult)
def analyze_release_impact(
    release_id: str,
    payload: ReleaseImpactRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> ReleaseImpactResult:
    release = db.get(Release, release_id)
    if release is None or release.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Release is unavailable")
    deployment = db.scalar(
        select(Deployment)
        .where(
            Deployment.release_id == release.id,
            Deployment.environment == DeploymentEnvironment.production,
            Deployment.status.in_([DeploymentStatus.succeeded, DeploymentStatus.in_progress]),
        )
        .order_by(Deployment.deployed_at.desc())
        .limit(1)
    )
    if deployment is None:
        deployment = db.scalar(
            select(Deployment)
            .where(Deployment.release_id == release.id)
            .order_by(Deployment.deployed_at.desc())
            .limit(1)
        )
    if deployment is None:
        raise HTTPException(status_code=409, detail="Release has no deployment timestamp")

    if payload.end_at:
        after_end = payload.end_at
    else:
        after_end = datetime.now(timezone.utc)
    if deployment.deployed_at.tzinfo is None:
        deployment_deployed_at = deployment.deployed_at.replace(tzinfo=timezone.utc)
    else:
        deployment_deployed_at = deployment.deployed_at.astimezone(timezone.utc)
    after_end = max(after_end, deployment_deployed_at)
    if payload.end_at is None:
        # Keep both sides comparable: never let an old release compare 14 days with months.
        after_end = min(after_end, deployment_deployed_at + timedelta(days=payload.window_days))
    before_start = deployment_deployed_at - timedelta(days=payload.window_days)
    before_end = deployment_deployed_at
    after_start = deployment_deployed_at

    before_counts = sequential_funnel_counts(
        db,
        workspace_id=workspace.id,
        steps=payload.steps,
        start_at=before_start,
        end_at=before_end,
        product_id=release.product_id,
    )
    after_counts = sequential_funnel_counts(
        db,
        workspace_id=workspace.id,
        steps=payload.steps,
        start_at=after_start,
        end_at=after_end,
        product_id=release.product_id,
    )
    before_entered, before_converted = before_counts[0], before_counts[-1]
    after_entered, after_converted = after_counts[0], after_counts[-1]
    before_rate = before_converted / before_entered if before_entered else 0.0
    after_rate = after_converted / after_entered if after_entered else 0.0

    segment_before = []
    segment_after = []
    if payload.segment_dimension:
        before_segments = funnel_counts_by_segment(
            db,
            workspace_id=workspace.id,
            dimension=payload.segment_dimension,
            steps=payload.steps,
            start_at=before_start,
            end_at=before_end,
            product_id=release.product_id,
        )
        after_segments = funnel_counts_by_segment(
            db,
            workspace_id=workspace.id,
            dimension=payload.segment_dimension,
            steps=payload.steps,
            start_at=after_start,
            end_at=after_end,
            product_id=release.product_id,
        )
        segment_before = [
            {"segment": value or "Unknown", "entered_users": counts[0], "converted_users": counts[-1],
             "conversion_rate": counts[-1] / counts[0] if counts[0] else 0.0}
            for value, counts in before_segments
        ]
        segment_after = [
            {"segment": value or "Unknown", "entered_users": counts[0], "converted_users": counts[-1],
             "conversion_rate": counts[-1] / counts[0] if counts[0] else 0.0}
            for value, counts in after_segments
        ]

    pr_ids = db.scalars(
        select(ReleasePullRequest.pull_request_id).where(ReleasePullRequest.release_id == release.id)
    ).all()
    prs = list(db.scalars(select(PullRequest).where(PullRequest.id.in_(pr_ids))).all()) if pr_ids else []
    feature_ids = db.scalars(
        select(ReleaseFeature.feature_id).where(ReleaseFeature.release_id == release.id)
    ).all()
    features = list(db.scalars(select(ProductFeature).where(ProductFeature.id.in_(feature_ids))).all()) if feature_ids else []

    relative_change = (after_rate - before_rate) / before_rate if before_rate else None
    comparison = (
        two_proportion_comparison(
            control_count=before_entered,
            control_conversions=before_converted,
            treatment_count=after_entered,
            treatment_conversions=after_converted,
        )
        if before_entered and after_entered
        else None
    )
    evidence = (
        "Temporal association only: the observed before/after difference follows deployment time "
        "but does not establish causation. Small or incomplete samples require further evidence."
    )
    return ReleaseImpactResult(
        release_id=release.id,
        release_name=release.name,
        release_version=release.version,
        deployment_environment=deployment.environment.value,
        deployment_at=deployment_deployed_at,
        before=ReleaseImpactPeriod(
            start_at=before_start,
            end_at=before_end,
            entered_users=before_entered,
            converted_users=before_converted,
            conversion_rate=before_rate,
        ),
        after=ReleaseImpactPeriod(
            start_at=after_start,
            end_at=after_end,
            entered_users=after_entered,
            converted_users=after_converted,
            conversion_rate=after_rate,
        ),
        absolute_change=after_rate - before_rate,
        relative_change=relative_change,
        confidence_interval_95=comparison["confidence_interval_95"] if comparison else None,
        p_value=comparison["p_value"] if comparison else None,
        statistically_significant=bool(comparison and comparison["statistically_significant"]),
        sample_size_adequacy=(
            comparison["sample_size_adequacy"] if comparison else "insufficient_for_reliable_inference"
        ),
        related_pull_requests=prs,
        related_features=features,
        segment_before=segment_before,
        segment_after=segment_after,
        evidence=evidence,
    )


@router.get("/{release_id}", response_model=ReleaseDetail)
def get_release(
    release_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> ReleaseDetail:
    release = db.get(Release, release_id)
    if release is None or release.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Release is unavailable")
    pr_ids = db.scalars(
        select(ReleasePullRequest.pull_request_id).where(ReleasePullRequest.release_id == release.id)
    ).all()
    prs = list(db.scalars(select(PullRequest).where(PullRequest.id.in_(pr_ids))).all()) if pr_ids else []
    feature_ids = db.scalars(
        select(ReleaseFeature.feature_id).where(ReleaseFeature.release_id == release.id)
    ).all()
    features = list(db.scalars(select(ProductFeature).where(ProductFeature.id.in_(feature_ids))).all()) if feature_ids else []
    deployments = list(
        db.scalars(select(Deployment).where(Deployment.release_id == release.id).order_by(Deployment.deployed_at)).all()
    )
    return ReleaseDetail.model_validate({
        **release.__dict__,
        "pull_requests": prs,
        "features": features,
        "deployments": deployments,
    })
