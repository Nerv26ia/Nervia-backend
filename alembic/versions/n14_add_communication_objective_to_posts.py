"""Add posts.communication_objective for client-facing per-post communication type.

Revision ID: n14_communication_objective
Revises: n13_post_image_candidates
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision = "n14_communication_objective"
down_revision = "n13_post_image_candidates"
branch_labels = None
depends_on = None


def _mysql_column_exists(bind, table: str, column: str) -> bool:
    r = bind.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    ).scalar()
    return int(r or 0) > 0


def _sqlite_column_names(bind, table: str) -> set[str]:
    rows = bind.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {str(r[1]) for r in rows}


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "mysql":
        if not _mysql_column_exists(bind, "posts", "communication_objective"):
            op.add_column(
                "posts",
                sa.Column("communication_objective", sa.String(64), nullable=True),
            )
            op.create_index(
                "ix_posts_communication_objective",
                "posts",
                ["communication_objective"],
                unique=False,
            )
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "posts")
        if "communication_objective" not in cols:
            op.add_column(
                "posts",
                sa.Column("communication_objective", sa.String(64), nullable=True),
            )
            op.create_index(
                "ix_posts_communication_objective",
                "posts",
                ["communication_objective"],
                unique=False,
            )
    else:
        op.add_column(
            "posts",
            sa.Column("communication_objective", sa.String(64), nullable=True),
        )
        op.create_index(
            "ix_posts_communication_objective",
            "posts",
            ["communication_objective"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    try:
        op.drop_index("ix_posts_communication_objective", table_name="posts")
    except Exception:
        pass

    if dialect == "mysql":
        if _mysql_column_exists(bind, "posts", "communication_objective"):
            op.drop_column("posts", "communication_objective")
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "posts")
        if "communication_objective" in cols:
            op.drop_column("posts", "communication_objective")
    else:
        op.drop_column("posts", "communication_objective")
