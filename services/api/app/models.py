import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


class WorkspaceRole(str, enum.Enum):
    owner = "owner"
    admin = "admin"
    analyst = "analyst"
    viewer = "viewer"


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    users: Mapped[list["WorkspaceMember"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")
    products: Mapped[list["Product"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")
    tracked_users: Mapped[list["TrackedProductUser"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    auth_sessions: Mapped[list["AuthSession"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_user_revoked", "user_id", "revoked_at"),
        Index("ix_auth_sessions_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="auth_sessions")


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[WorkspaceRole] = mapped_column(Enum(WorkspaceRole), default=WorkspaceRole.viewer, nullable=False)

    workspace: Mapped["Workspace"] = relationship(back_populates="users")
    user: Mapped["User"] = relationship(back_populates="memberships")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", name="uq_product_workspace_slug"),
        Index("ix_products_workspace", "workspace_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped["Workspace"] = relationship(back_populates="products")
    events: Mapped[list["ProductEvent"]] = relationship(back_populates="product")
    tracked_users: Mapped[list["TrackedProductUser"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class TrackedProductUser(Base):
    __tablename__ = "product_users"
    __table_args__ = (
        UniqueConstraint("product_id", "external_user_id", name="uq_product_user_product_external_id"),
        Index("ix_product_users_workspace_product_registered_at", "workspace_id", "product_id", "registered_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    registered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped["Workspace"] = relationship(back_populates="tracked_users")
    product: Mapped["Product"] = relationship(back_populates="tracked_users")


class ReleaseStatus(str, enum.Enum):
    planned = "planned"
    in_progress = "in_progress"
    deployed = "deployed"
    cancelled = "cancelled"


class DeploymentEnvironment(str, enum.Enum):
    development = "development"
    staging = "staging"
    production = "production"


class DeploymentStatus(str, enum.Enum):
    pending = "pending"
    in_progress = "in_progress"
    succeeded = "succeeded"
    failed = "failed"
    rolled_back = "rolled_back"


class PullRequestStatus(str, enum.Enum):
    open = "open"
    merged = "merged"
    closed = "closed"


class Commit(Base):
    __tablename__ = "commits"
    __table_args__ = (
        UniqueConstraint("workspace_id", "sha", name="uq_commit_workspace_sha"),
        Index("ix_commits_workspace_product", "workspace_id", "product_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(String(1000), nullable=False)
    author: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PullRequestCommit(Base):
    __tablename__ = "pull_request_commits"
    __table_args__ = (
        UniqueConstraint("pull_request_id", "commit_id", name="uq_pull_request_commit"),
        Index("ix_pull_request_commits_commit", "commit_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    pull_request_id: Mapped[str] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=False)
    commit_id: Mapped[str] = mapped_column(ForeignKey("commits.id", ondelete="CASCADE"), nullable=False)


class ProductFeature(Base):
    __tablename__ = "product_features"
    __table_args__ = (
        UniqueConstraint("workspace_id", "product_id", "key", name="uq_product_feature_workspace_product_key"),
        Index("ix_product_features_workspace_product", "workspace_id", "product_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    area: Mapped[str] = mapped_column(String(100), nullable=False)
    owner: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    affected_platforms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Release(Base):
    __tablename__ = "releases"
    __table_args__ = (
        UniqueConstraint("workspace_id", "product_id", "version", name="uq_release_workspace_product_version"),
        Index("ix_releases_workspace_product_released", "workspace_id", "product_id", "released_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(4000), nullable=False, default="")
    status: Mapped[ReleaseStatus] = mapped_column(Enum(ReleaseStatus), nullable=False, default=ReleaseStatus.planned)
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PullRequest(Base):
    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("workspace_id", "product_id", "number", name="uq_pull_request_workspace_product_number"),
        Index("ix_pull_requests_workspace_product_merged", "workspace_id", "product_id", "merged_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    number: Mapped[int] = mapped_column(nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(String(4000), nullable=False, default="")
    status: Mapped[PullRequestStatus] = mapped_column(Enum(PullRequestStatus), nullable=False, default=PullRequestStatus.open)
    author: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    labels: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    affected_platforms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    merged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ReleasePullRequest(Base):
    __tablename__ = "release_pull_requests"
    __table_args__ = (
        UniqueConstraint("release_id", "pull_request_id", name="uq_release_pull_request"),
        Index("ix_release_pull_requests_release", "release_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    release_id: Mapped[str] = mapped_column(ForeignKey("releases.id", ondelete="CASCADE"), nullable=False)
    pull_request_id: Mapped[str] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=False)


class PullRequestFeature(Base):
    __tablename__ = "pull_request_features"
    __table_args__ = (
        UniqueConstraint("pull_request_id", "feature_id", name="uq_pull_request_feature"),
        Index("ix_pull_request_features_feature", "feature_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    pull_request_id: Mapped[str] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=False)
    feature_id: Mapped[str] = mapped_column(ForeignKey("product_features.id", ondelete="CASCADE"), nullable=False)
    affected_platforms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class ReleaseFeature(Base):
    __tablename__ = "release_features"
    __table_args__ = (
        UniqueConstraint("release_id", "feature_id", name="uq_release_feature"),
        Index("ix_release_features_feature", "feature_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    release_id: Mapped[str] = mapped_column(ForeignKey("releases.id", ondelete="CASCADE"), nullable=False)
    feature_id: Mapped[str] = mapped_column(ForeignKey("product_features.id", ondelete="CASCADE"), nullable=False)
    affected_platforms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    change_summary: Mapped[str] = mapped_column(String(2000), nullable=False, default="")


class Deployment(Base):
    __tablename__ = "deployments"
    __table_args__ = (
        Index("ix_deployments_release_environment", "release_id", "environment", "deployed_at"),
        UniqueConstraint("release_id", "environment", "deployed_at", name="uq_deployment_release_environment_time"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    release_id: Mapped[str] = mapped_column(ForeignKey("releases.id", ondelete="CASCADE"), nullable=False)
    environment: Mapped[DeploymentEnvironment] = mapped_column(Enum(DeploymentEnvironment), nullable=False)
    status: Mapped[DeploymentStatus] = mapped_column(Enum(DeploymentStatus), nullable=False, default=DeploymentStatus.pending)
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FeedbackRecord(Base):
    __tablename__ = "feedback_records"
    __table_args__ = (
        UniqueConstraint("workspace_id", "feedback_id", name="uq_feedback_workspace_external_id"),
        Index("ix_feedback_workspace_product_time", "workspace_id", "product_id", "submitted_at"),
        Index("ix_feedback_sentiment_topic", "workspace_id", "sentiment", "primary_topic"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    feedback_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    text: Mapped[str] = mapped_column(String(8000), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sentiment: Mapped[str] = mapped_column(String(20), nullable=False, default="neutral")
    sentiment_confidence: Mapped[float] = mapped_column(nullable=False, default=0.0)
    primary_topic: Mapped[str] = mapped_column(String(100), nullable=False, default="general")
    topics: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    issue_category: Mapped[str] = mapped_column(String(100), nullable=False, default="general_suggestion")
    feature_key: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    feature_confidence: Mapped[float] = mapped_column(nullable=False, default=0.0)
    processing_status: Mapped[str] = mapped_column(String(30), nullable=False, default="processed")
    processing_error: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FeedbackCluster(Base):
    __tablename__ = "feedback_clusters"
    __table_args__ = (
        Index("ix_feedback_clusters_workspace_product", "workspace_id", "product_id", "latest_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(String(2000), nullable=False)
    primary_topic: Mapped[str] = mapped_column(String(100), nullable=False)
    dominant_sentiment: Mapped[str] = mapped_column(String(20), nullable=False)
    feedback_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    representative_feedback: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latest_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExperimentStatus(str, enum.Enum):
    draft = "draft"
    running = "running"
    completed = "completed"
    cancelled = "cancelled"


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (
        UniqueConstraint("workspace_id", "product_id", "experiment_key", name="uq_experiment_workspace_product_key"),
        Index("ix_experiments_workspace_product_status", "workspace_id", "product_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    experiment_key: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    hypothesis: Mapped[str] = mapped_column(String(2000), nullable=False)
    description: Mapped[str] = mapped_column(String(4000), nullable=False, default="")
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    control_group: Mapped[str] = mapped_column(String(100), nullable=False)
    treatment_groups: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    primary_metric: Mapped[str] = mapped_column(String(100), nullable=False)
    secondary_metrics: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    assignment: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[ExperimentStatus] = mapped_column(Enum(ExperimentStatus), nullable=False, default=ExperimentStatus.running)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExperimentArmOutcome(Base):
    """Aggregate denominator and conversions for one experiment arm and metric."""

    __tablename__ = "experiment_arm_outcomes"
    __table_args__ = (
        UniqueConstraint("experiment_id", "arm", "metric", name="uq_experiment_arm_metric"),
        CheckConstraint("participants > 0", name="ck_experiment_outcome_participants"),
        CheckConstraint(
            "conversions >= 0 AND conversions <= participants", name="ck_experiment_outcome_conversions"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False)
    arm: Mapped[str] = mapped_column(String(100), nullable=False)
    metric: Mapped[str] = mapped_column(String(100), nullable=False)
    participants: Mapped[int] = mapped_column(Integer, nullable=False)
    conversions: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Investigation(Base):
    """A persisted, reproducible investigation run and its complete report."""

    __tablename__ = "investigations"
    __table_args__ = (
        Index("ix_investigations_workspace_created", "workspace_id", "created_at"),
        Index("ix_investigations_product", "product_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    question: Mapped[str] = mapped_column(String(2000), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    headline: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    interpreter: Mapped[str] = mapped_column(String(100), nullable=False)
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InvestigationCheckpoint(Base):
    """One executed node of the bounded investigation graph."""

    __tablename__ = "investigation_checkpoints"
    __table_args__ = (UniqueConstraint("investigation_id", "sequence", name="uq_investigation_checkpoint"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    node: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[str] = mapped_column(String(1000), nullable=False)
    duration_ms: Mapped[float] = mapped_column(nullable=False)
    state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class ApiKey(Base):
    """Workspace-scoped ingestion credential. Only a SHA-256 digest is stored."""

    __tablename__ = "api_keys"
    __table_args__ = (Index("ix_api_keys_workspace", "workspace_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_workspace_created", "workspace_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProductEvent(Base):
    __tablename__ = "product_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "event_id", name="uq_product_event_workspace_event_id"),
        Index("ix_product_events_workspace_timestamp", "workspace_id", "event_timestamp"),
        Index("ix_product_events_product_timestamp", "product_id", "event_timestamp"),
        Index("ix_product_events_event_name_timestamp", "workspace_id", "event_name", "event_timestamp"),
        Index("ix_product_events_user_timestamp", "workspace_id", "user_id", "event_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_name: Mapped[str] = mapped_column(String(100), nullable=False)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    anonymous_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    device: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    operating_system: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    platform: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    app_version: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    country: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    user_type: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    acquisition_channel: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    properties: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    product: Mapped["Product"] = relationship(back_populates="events")
