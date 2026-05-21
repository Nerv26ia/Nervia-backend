"""Add post_image_candidates.generation_batch_id (group options from one generation run).

Revision ID: n15_image_candidate_generation_batch
Revises: n14_communication_objective
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision = "n15_image_candidate_generation_batch"
down_revision = "n14_communication_objective"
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
        if not _mysql_column_exists(bind, "post_image_candidates", "generation_batch_id"):
            op.add_column(
                "post_image_candidates",
                sa.Column("generation_batch_id", sa.CHAR(36), nullable=True),
            )
            op.create_index(
                "ix_post_image_candidates_generation_batch",
                "post_image_candidates",
                ["generation_batch_id"],
                unique=False,
            )
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "post_image_candidates")
        if "generation_batch_id" not in cols:
            op.add_column(
                "post_image_candidates",
                sa.Column("generation_batch_id", sa.CHAR(36), nullable=True),
            )
            op.create_index(
                "ix_post_image_candidates_generation_batch",
                "post_image_candidates",
                ["generation_batch_id"],
                unique=False,
            )
    else:
        op.add_column(
            "post_image_candidates",
            sa.Column("generation_batch_id", sa.CHAR(36), nullable=True),
        )
        op.create_index(
            "ix_post_image_candidates_generation_batch",
            "post_image_candidates",
            ["generation_batch_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    try:
        op.drop_index(
            "ix_post_image_candidates_generation_batch",
            table_name="post_image_candidates",
        )
    except Exception:
        pass

    if dialect == "mysql":
        if _mysql_column_exists(bind, "post_image_candidates", "generation_batch_id"):
            op.drop_column("post_image_candidates", "generation_batch_id")
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "post_image_candidates")
        if "generation_batch_id" in cols:
            op.drop_column("post_image_candidates", "generation_batch_id")
    else:
        op.drop_column("post_image_candidates", "generation_batch_id")
