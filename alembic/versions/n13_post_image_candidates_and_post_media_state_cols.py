"""Per-post image candidates table + optional post-level media state columns.

Revision ID: n13_post_image_candidates
Revises: n12_normalize_post_media

Adds:
- post_image_candidates: multiple stored images per post (token + URL + source).
- posts.selected_post_image_candidate_id: UUID of the chosen candidate (no DB FK to
  avoid circular FK with SQLite create_all / some MySQL DDL orders; enforce in app).
- posts.image_generation_status: coarse lifecycle for async image gen (nullable = legacy).
- posts.final_media_source: how the publish image was produced (none/upload/ai_generated).

Existing text-only posts: all new columns NULL; no new rows in post_image_candidates.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision = "n13_post_image_candidates"
down_revision = "n12_normalize_post_media"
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


def _mysql_table_exists(bind, table: str) -> bool:
    r = bind.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
        ),
        {"t": table},
    ).scalar()
    return int(r or 0) > 0


def _sqlite_column_names(bind, table: str) -> set[str]:
    rows = bind.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {str(r[1]) for r in rows}


def _sqlite_table_exists(bind, table: str) -> bool:
    r = bind.execute(
        text("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=:t"),
        {"t": table},
    ).scalar()
    return int(r or 0) > 0


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "mysql":
        if not _mysql_table_exists(bind, "post_image_candidates"):
            op.create_table(
                "post_image_candidates",
                sa.Column("id", sa.CHAR(36), primary_key=True, nullable=False),
                sa.Column("post_id", sa.CHAR(36), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
                sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
                sa.Column("media_storage_token", sa.String(64), nullable=False),
                sa.Column("image_url", sa.Text(), nullable=False),
                sa.Column("source", sa.String(32), nullable=False),
                sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")),
            )
            op.create_index(
                "ix_post_image_candidates_post_id",
                "post_image_candidates",
                ["post_id"],
                unique=False,
            )
        if not _mysql_column_exists(bind, "posts", "selected_post_image_candidate_id"):
            op.add_column("posts", sa.Column("selected_post_image_candidate_id", sa.CHAR(36), nullable=True))
        if not _mysql_column_exists(bind, "posts", "image_generation_status"):
            op.add_column("posts", sa.Column("image_generation_status", sa.String(32), nullable=True))
        if not _mysql_column_exists(bind, "posts", "final_media_source"):
            op.add_column("posts", sa.Column("final_media_source", sa.String(32), nullable=True))
    elif dialect == "sqlite":
        if not _sqlite_table_exists(bind, "post_image_candidates"):
            op.create_table(
                "post_image_candidates",
                sa.Column("id", sa.CHAR(36), primary_key=True, nullable=False),
                sa.Column("post_id", sa.CHAR(36), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
                sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
                sa.Column("media_storage_token", sa.String(64), nullable=False),
                sa.Column("image_url", sa.Text(), nullable=False),
                sa.Column("source", sa.String(32), nullable=False),
                sa.Column(
                    "created_at",
                    sa.DateTime(timezone=True),
                    server_default=sa.text("(datetime('now'))"),
                ),
            )
            op.create_index(
                "ix_post_image_candidates_post_id",
                "post_image_candidates",
                ["post_id"],
                unique=False,
            )
        cols = _sqlite_column_names(bind, "posts")
        if "selected_post_image_candidate_id" not in cols:
            op.add_column("posts", sa.Column("selected_post_image_candidate_id", sa.CHAR(36), nullable=True))
        if "image_generation_status" not in cols:
            op.add_column("posts", sa.Column("image_generation_status", sa.String(32), nullable=True))
        if "final_media_source" not in cols:
            op.add_column("posts", sa.Column("final_media_source", sa.String(32), nullable=True))
    else:
        op.create_table(
            "post_image_candidates",
            sa.Column("id", sa.CHAR(36), primary_key=True, nullable=False),
            sa.Column("post_id", sa.CHAR(36), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("media_storage_token", sa.String(64), nullable=False),
            sa.Column("image_url", sa.Text(), nullable=False),
            sa.Column("source", sa.String(32), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index(
            "ix_post_image_candidates_post_id",
            "post_image_candidates",
            ["post_id"],
            unique=False,
        )
        op.add_column("posts", sa.Column("selected_post_image_candidate_id", sa.CHAR(36), nullable=True))
        op.add_column("posts", sa.Column("image_generation_status", sa.String(32), nullable=True))
        op.add_column("posts", sa.Column("final_media_source", sa.String(32), nullable=True))

    # Non-dialect-specific indexes (idempotent where supported)
    try:
        op.create_index("ix_posts_image_generation_status", "posts", ["image_generation_status"], unique=False)
    except Exception:
        pass
    try:
        op.create_index("ix_posts_selected_candidate", "posts", ["selected_post_image_candidate_id"], unique=False)
    except Exception:
        pass


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    for idx in ("ix_posts_selected_candidate", "ix_posts_image_generation_status"):
        try:
            op.drop_index(idx, table_name="posts")
        except Exception:
            pass

    if dialect == "mysql":
        for col in ("final_media_source", "image_generation_status", "selected_post_image_candidate_id"):
            if _mysql_column_exists(bind, "posts", col):
                op.drop_column("posts", col)
        if _mysql_table_exists(bind, "post_image_candidates"):
            op.drop_index("ix_post_image_candidates_post_id", table_name="post_image_candidates")
            op.drop_table("post_image_candidates")
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "posts")
        for col in ("final_media_source", "image_generation_status", "selected_post_image_candidate_id"):
            if col in cols:
                op.drop_column("posts", col)
        if _sqlite_table_exists(bind, "post_image_candidates"):
            op.drop_index("ix_post_image_candidates_post_id", table_name="post_image_candidates")
            op.drop_table("post_image_candidates")
    else:
        op.drop_column("posts", "final_media_source")
        op.drop_column("posts", "image_generation_status")
        op.drop_column("posts", "selected_post_image_candidate_id")
        op.drop_table("post_image_candidates")
