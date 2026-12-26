"""Add feedback, issue-clustering and experiment entities."""

from alembic import op
import sqlalchemy as sa


revision = "20261223_006"
down_revision = "20261223_005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "commits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("message", sa.String(1000), nullable=False),
        sa.Column("author", sa.String(200)),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "sha", name="uq_commit_workspace_sha"),
    )
    op.create_index("ix_commits_workspace_product", "commits", ["workspace_id", "product_id"])

    op.create_table(
        "pull_request_commits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("pull_request_id", sa.String(36), nullable=False),
        sa.Column("commit_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["pull_request_id"], ["pull_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["commit_id"], ["commits.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("pull_request_id", "commit_id", name="uq_pull_request_commit"),
    )
    op.create_index("ix_pull_request_commits_commit", "pull_request_commits", ["commit_id"])

    op.create_table(
        "feedback_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("feedback_id", sa.String(128), nullable=False),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("text", sa.String(8000), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False),
        sa.Column("sentiment", sa.String(20), nullable=False),
        sa.Column("sentiment_confidence", sa.Float(), nullable=False),
        sa.Column("primary_topic", sa.String(100), nullable=False),
        sa.Column("topics", sa.JSON(), nullable=False),
        sa.Column("issue_category", sa.String(100), nullable=False),
        sa.Column("feature_key", sa.String(100)),
        sa.Column("feature_confidence", sa.Float(), nullable=False),
        sa.Column("processing_status", sa.String(30), nullable=False),
        sa.Column("processing_error", sa.String(1000)),
        sa.Column("summary", sa.String(1000)),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "feedback_id", name="uq_feedback_workspace_external_id"),
    )
    op.create_index("ix_feedback_workspace_product_time", "feedback_records", ["workspace_id", "product_id", "submitted_at"])
    op.create_index("ix_feedback_sentiment_topic", "feedback_records", ["workspace_id", "sentiment", "primary_topic"])

    op.create_table(
        "feedback_clusters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("primary_topic", sa.String(100), nullable=False),
        sa.Column("dominant_sentiment", sa.String(20), nullable=False),
        sa.Column("feedback_count", sa.Integer(), nullable=False),
        sa.Column("representative_feedback", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_feedback_clusters_workspace_product", "feedback_clusters", ["workspace_id", "product_id", "latest_at"])

    op.create_table(
        "experiments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("experiment_key", sa.String(100), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("hypothesis", sa.String(2000), nullable=False),
        sa.Column("description", sa.String(4000), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True)),
        sa.Column("control_group", sa.String(100), nullable=False),
        sa.Column("treatment_groups", sa.JSON(), nullable=False),
        sa.Column("primary_metric", sa.String(100), nullable=False),
        sa.Column("secondary_metrics", sa.JSON(), nullable=False),
        sa.Column("assignment", sa.JSON(), nullable=False),
        sa.Column("status", sa.Enum("draft", "running", "completed", "cancelled", name="experimentstatus"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "product_id", "experiment_key", name="uq_experiment_workspace_product_key"),
    )
    op.create_index("ix_experiments_workspace_product_status", "experiments", ["workspace_id", "product_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_experiments_workspace_product_status", table_name="experiments")
    op.drop_table("experiments")
    op.drop_index("ix_feedback_clusters_workspace_product", table_name="feedback_clusters")
    op.drop_table("feedback_clusters")
    op.drop_index("ix_feedback_sentiment_topic", table_name="feedback_records")
    op.drop_index("ix_feedback_workspace_product_time", table_name="feedback_records")
    op.drop_table("feedback_records")
    op.drop_index("ix_pull_request_commits_commit", table_name="pull_request_commits")
    op.drop_table("pull_request_commits")
    op.drop_index("ix_commits_workspace_product", table_name="commits")
    op.drop_table("commits")
    sa.Enum(name="experimentstatus").drop(op.get_bind(), checkfirst=True)
