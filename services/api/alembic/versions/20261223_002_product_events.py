"""Add products and product event storage."""

from alembic import op
import sqlalchemy as sa


revision = "20261223_002"
down_revision = "20261223_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "slug", name="uq_product_workspace_slug"),
    )
    op.create_index("ix_products_workspace", "products", ["workspace_id"], unique=False)
    op.create_table(
        "product_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("event_name", sa.String(length=100), nullable=False),
        sa.Column("event_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=True),
        sa.Column("anonymous_id", sa.String(length=128), nullable=True),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("device", sa.String(length=80), nullable=True),
        sa.Column("operating_system", sa.String(length=80), nullable=True),
        sa.Column("platform", sa.String(length=80), nullable=True),
        sa.Column("app_version", sa.String(length=80), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("user_type", sa.String(length=80), nullable=True),
        sa.Column("acquisition_channel", sa.String(length=100), nullable=True),
        sa.Column("properties", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "event_id", name="uq_product_event_workspace_event_id"),
    )
    op.create_index(
        "ix_product_events_workspace_timestamp", "product_events", ["workspace_id", "event_timestamp"], unique=False
    )
    op.create_index(
        "ix_product_events_product_timestamp", "product_events", ["product_id", "event_timestamp"], unique=False
    )
    op.create_index(
        "ix_product_events_event_name_timestamp",
        "product_events",
        ["workspace_id", "event_name", "event_timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_product_events_user_timestamp", "product_events", ["workspace_id", "user_id", "event_timestamp"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_product_events_user_timestamp", table_name="product_events")
    op.drop_index("ix_product_events_event_name_timestamp", table_name="product_events")
    op.drop_index("ix_product_events_product_timestamp", table_name="product_events")
    op.drop_index("ix_product_events_workspace_timestamp", table_name="product_events")
    op.drop_table("product_events")
    op.drop_index("ix_products_workspace", table_name="products")
    op.drop_table("products")
