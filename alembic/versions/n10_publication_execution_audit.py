"""Publication execution audit: JSON snapshot, optional task link, post_id for manual publishes.

Revision ID: n10_publication_execution_audit
Revises: n9_post_status_publishing
Create Date: 2026-04-14
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = "n10_publication_execution_audit"
down_revision = "n9_post_status_publishing"
branch_labels = None
depends_on = None


def _drop_fk_to_table(inspector, table: str, referred: str) -> None:
    for fk in inspector.get_foreign_keys(table):
        if fk.get("referred_table") == referred and fk.get("name"):
            op.drop_constraint(fk["name"], table, type_="foreignkey")
            return


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    _drop_fk_to_table(inspector, "publication_execution_logs", "scheduled_publication_tasks")

    op.add_column(
        "publication_execution_logs",
        sa.Column("audit_context", sa.JSON(), nullable=True),
    )
    op.add_column(
        "publication_execution_logs",
        sa.Column("post_id", mysql.CHAR(length=36), nullable=True),
    )

    op.alter_column(
        "publication_execution_logs",
        "scheduled_publication_task_id",
        existing_type=mysql.CHAR(length=36),
        nullable=True,
    )

    op.create_foreign_key(
        "fk_pel_scheduled_publication_task_id",
        "publication_execution_logs",
        "scheduled_publication_tasks",
        ["scheduled_publication_task_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_pel_post_id",
        "publication_execution_logs",
        "posts",
        ["post_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_pel_tenant_post", "publication_execution_logs", ["tenant_id", "post_id"])


def downgrade() -> None:
    op.drop_index("ix_pel_tenant_post", table_name="publication_execution_logs")
    op.drop_constraint("fk_pel_post_id", "publication_execution_logs", type_="foreignkey")
    op.drop_constraint("fk_pel_scheduled_publication_task_id", "publication_execution_logs", type_="foreignkey")

    op.execute(
        "DELETE FROM publication_execution_logs WHERE scheduled_publication_task_id IS NULL"
    )

    op.alter_column(
        "publication_execution_logs",
        "scheduled_publication_task_id",
        existing_type=mysql.CHAR(length=36),
        nullable=False,
    )

    op.create_foreign_key(
        "fk_pel_scheduled_publication_task_id",
        "publication_execution_logs",
        "scheduled_publication_tasks",
        ["scheduled_publication_task_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.drop_column("publication_execution_logs", "post_id")
    op.drop_column("publication_execution_logs", "audit_context")
