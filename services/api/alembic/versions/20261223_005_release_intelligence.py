"""Add Product Release Intelligence entities."""

from alembic import op
import sqlalchemy as sa


revision = "20261223_005"
down_revision = "20261223_004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_features",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("area", sa.String(100), nullable=False),
        sa.Column("owner", sa.String(200)),
        sa.Column("affected_platforms", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "product_id", "key", name="uq_product_feature_workspace_product_key"),
    )
    op.create_index("ix_product_features_workspace_product", "product_features", ["workspace_id", "product_id"])

    op.create_table(
        "releases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("version", sa.String(100), nullable=False),
        sa.Column("description", sa.String(4000), nullable=False),
        sa.Column("status", sa.Enum("planned", "in_progress", "deployed", "cancelled", name="releasestatus"), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "product_id", "version", name="uq_release_workspace_product_version"),
    )
    op.create_index("ix_releases_workspace_product_released", "releases", ["workspace_id", "product_id", "released_at"])

    op.create_table(
        "pull_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("description", sa.String(4000), nullable=False),
        sa.Column("status", sa.Enum("open", "merged", "closed", name="pullrequeststatus"), nullable=False),
        sa.Column("author", sa.String(200)),
        sa.Column("labels", sa.JSON(), nullable=False),
        sa.Column("affected_platforms", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "product_id", "number", name="uq_pull_request_workspace_product_number"),
    )
    op.create_index("ix_pull_requests_workspace_product_merged", "pull_requests", ["workspace_id", "product_id", "merged_at"])

    op.create_table(
        "release_pull_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(36), nullable=False),
        sa.Column("pull_request_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["release_id"], ["releases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pull_request_id"], ["pull_requests.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("release_id", "pull_request_id", name="uq_release_pull_request"),
    )
    op.create_index("ix_release_pull_requests_release", "release_pull_requests", ["release_id"])

    op.create_table(
        "pull_request_features",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("pull_request_id", sa.String(36), nullable=False),
        sa.Column("feature_id", sa.String(36), nullable=False),
        sa.Column("affected_platforms", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["pull_request_id"], ["pull_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["feature_id"], ["product_features.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("pull_request_id", "feature_id", name="uq_pull_request_feature"),
    )
    op.create_index("ix_pull_request_features_feature", "pull_request_features", ["feature_id"])

    op.create_table(
        "release_features",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(36), nullable=False),
        sa.Column("feature_id", sa.String(36), nullable=False),
        sa.Column("affected_platforms", sa.JSON(), nullable=False),
        sa.Column("change_summary", sa.String(2000), nullable=False),
        sa.ForeignKeyConstraint(["release_id"], ["releases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["feature_id"], ["product_features.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("release_id", "feature_id", name="uq_release_feature"),
    )
    op.create_index("ix_release_features_feature", "release_features", ["feature_id"])

    op.create_table(
        "deployments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(36), nullable=False),
        sa.Column("environment", sa.Enum("development", "staging", "production", name="deploymentenvironment"), nullable=False),
        sa.Column("status", sa.Enum("pending", "in_progress", "succeeded", "failed", "rolled_back", name="deploymentstatus"), nullable=False),
        sa.Column("deployed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("commit_sha", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["release_id"], ["releases.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("release_id", "environment", "deployed_at", name="uq_deployment_release_environment_time"),
    )
    op.create_index("ix_deployments_release_environment", "deployments", ["release_id", "environment", "deployed_at"])


def downgrade() -> None:
    op.drop_index("ix_deployments_release_environment", table_name="deployments")
    op.drop_table("deployments")
    op.drop_index("ix_release_features_feature", table_name="release_features")
    op.drop_table("release_features")
    op.drop_index("ix_pull_request_features_feature", table_name="pull_request_features")
    op.drop_table("pull_request_features")
    op.drop_index("ix_release_pull_requests_release", table_name="release_pull_requests")
    op.drop_table("release_pull_requests")
    op.drop_index("ix_pull_requests_workspace_product_merged", table_name="pull_requests")
    op.drop_table("pull_requests")
    op.drop_index("ix_releases_workspace_product_released", table_name="releases")
    op.drop_table("releases")
    op.drop_index("ix_product_features_workspace_product", table_name="product_features")
    op.drop_table("product_features")
    sa.Enum(name="deploymentstatus").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="deploymentenvironment").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="pullrequeststatus").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="releasestatus").drop(op.get_bind(), checkfirst=True)
