"""Add tracked product users for registration cohorts."""

import hashlib

from alembic import context, op
import sqlalchemy as sa


revision = "20261223_003"
down_revision = "20261223_002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("external_user_id", sa.String(length=128), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id", "external_user_id", name="uq_product_user_product_external_id"),
    )
    op.create_index(
        "ix_product_users_workspace_product_registered_at",
        "product_users",
        ["workspace_id", "product_id", "registered_at"],
        unique=False,
    )
    if context.is_offline_mode() or op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            INSERT INTO product_users (id, workspace_id, product_id, external_user_id, registered_at)
            SELECT md5(workspace_id || ':' || product_id || ':' || user_id),
                   workspace_id,
                   product_id,
                   user_id,
                   MIN(CASE WHEN event_name = 'user_registered' THEN event_timestamp END)
            FROM product_events
            WHERE user_id IS NOT NULL
            GROUP BY workspace_id, product_id, user_id
            """
        )
    elif op.get_bind().dialect.name == "sqlite":
        connection = op.get_bind()
        product_events = sa.table(
            "product_events",
            sa.column("workspace_id", sa.String()),
            sa.column("product_id", sa.String()),
            sa.column("user_id", sa.String()),
            sa.column("event_name", sa.String()),
            sa.column("event_timestamp", sa.DateTime(timezone=True)),
        )
        product_users = sa.table(
            "product_users",
            sa.column("id", sa.String()),
            sa.column("workspace_id", sa.String()),
            sa.column("product_id", sa.String()),
            sa.column("external_user_id", sa.String()),
            sa.column("registered_at", sa.DateTime(timezone=True)),
        )
        rows = connection.execute(
            sa.select(
                product_events.c.workspace_id,
                product_events.c.product_id,
                product_events.c.user_id,
                sa.func.min(
                    sa.case(
                        (product_events.c.event_name == "user_registered", product_events.c.event_timestamp)
                    )
                ).label("registered_at"),
            )
            .where(product_events.c.user_id.is_not(None))
            .group_by(
                product_events.c.workspace_id,
                product_events.c.product_id,
                product_events.c.user_id,
            )
        )
        batch = []
        for row in rows:
            identity = f"{row.workspace_id}:{row.product_id}:{row.user_id}"
            batch.append(
                {
                    "id": hashlib.md5(identity.encode("utf-8")).hexdigest(),
                    "workspace_id": row.workspace_id,
                    "product_id": row.product_id,
                    "external_user_id": row.user_id,
                    "registered_at": row.registered_at,
                }
            )
            if len(batch) == 5000:
                connection.execute(product_users.insert(), batch)
                batch.clear()
        if batch:
            connection.execute(product_users.insert(), batch)
    else:
        raise RuntimeError(f"Product user migration is unsupported for database dialect: {op.get_bind().dialect.name}")


def downgrade() -> None:
    op.drop_index("ix_product_users_workspace_product_registered_at", table_name="product_users")
    op.drop_table("product_users")
