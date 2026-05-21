"""Add first-class post media columns (IMAGE + TEXT); backfill from JSON metadata.

Revision ID: n11_post_media_columns
Revises: n10_publication_execution_audit

Safe to re-run when columns already exist (e.g. manual DDL or partial upgrade).
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision = "n11_post_media_columns"
down_revision = "n10_publication_execution_audit"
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


def _mysql_index_exists(bind, table: str, index_name: str) -> bool:
    r = bind.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
        ),
        {"t": table, "i": index_name},
    ).scalar()
    return int(r or 0) > 0


def _sqlite_column_names(bind, table: str) -> set[str]:
    rows = bind.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {str(r[1]) for r in rows}


def _sqlite_index_names(bind, table: str) -> set[str]:
    rows = bind.execute(text(f"PRAGMA index_list({table})")).fetchall()
    return {str(r[1]) for r in rows}


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "mysql":
        if not _mysql_column_exists(bind, "posts", "media_mode"):
            op.add_column("posts", sa.Column("media_mode", sa.String(32), nullable=True))
        if not _mysql_column_exists(bind, "posts", "image_url"):
            op.add_column("posts", sa.Column("image_url", sa.Text(), nullable=True))
        if not _mysql_column_exists(bind, "posts", "media_storage_token"):
            op.add_column("posts", sa.Column("media_storage_token", sa.String(64), nullable=True))
        if not _mysql_column_exists(bind, "posts", "ai_image_prompt"):
            op.add_column("posts", sa.Column("ai_image_prompt", sa.Text(), nullable=True))
        if not _mysql_index_exists(bind, "posts", "ix_posts_media_mode"):
            op.create_index("ix_posts_media_mode", "posts", ["media_mode"], unique=False)
    elif dialect == "sqlite":
        cols = _sqlite_column_names(bind, "posts")
        if "media_mode" not in cols:
            op.add_column("posts", sa.Column("media_mode", sa.String(32), nullable=True))
        if "image_url" not in cols:
            op.add_column("posts", sa.Column("image_url", sa.Text(), nullable=True))
        if "media_storage_token" not in cols:
            op.add_column("posts", sa.Column("media_storage_token", sa.String(64), nullable=True))
        if "ai_image_prompt" not in cols:
            op.add_column("posts", sa.Column("ai_image_prompt", sa.Text(), nullable=True))
        idx = _sqlite_index_names(bind, "posts")
        if "ix_posts_media_mode" not in idx:
            op.create_index("ix_posts_media_mode", "posts", ["media_mode"], unique=False)
    else:
        op.add_column("posts", sa.Column("media_mode", sa.String(32), nullable=True))
        op.add_column("posts", sa.Column("image_url", sa.Text(), nullable=True))
        op.add_column("posts", sa.Column("media_storage_token", sa.String(64), nullable=True))
        op.add_column("posts", sa.Column("ai_image_prompt", sa.Text(), nullable=True))
        op.create_index("ix_posts_media_mode", "posts", ["media_mode"], unique=False)

    if dialect == "mysql":
        op.execute(
            text(
                """
                UPDATE posts
                SET
                  media_mode = NULLIF(LOWER(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata, '$.media_mode')))), ''),
                  image_url = NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata, '$.image_url'))), ''),
                  media_storage_token = NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata, '$.media_storage_token'))), ''),
                  ai_image_prompt = NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata, '$.ai_image_prompt'))), '')
                WHERE metadata IS NOT NULL
                  AND JSON_TYPE(JSON_EXTRACT(metadata, '$.media_mode')) IS NOT NULL
                """
            )
        )
    elif dialect == "sqlite":
        op.execute(
            text(
                """
                UPDATE posts
                SET
                  media_mode = LOWER(TRIM(json_extract(metadata, '$.media_mode'))),
                  image_url = TRIM(json_extract(metadata, '$.image_url')),
                  media_storage_token = TRIM(json_extract(metadata, '$.media_storage_token')),
                  ai_image_prompt = TRIM(json_extract(metadata, '$.ai_image_prompt'))
                WHERE metadata IS NOT NULL
                  AND json_extract(metadata, '$.media_mode') IS NOT NULL
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "mysql":
        if _mysql_index_exists(bind, "posts", "ix_posts_media_mode"):
            op.drop_index("ix_posts_media_mode", table_name="posts")
        for col in ("ai_image_prompt", "media_storage_token", "image_url", "media_mode"):
            if _mysql_column_exists(bind, "posts", col):
                op.drop_column("posts", col)
    elif dialect == "sqlite":
        idx = _sqlite_index_names(bind, "posts")
        if "ix_posts_media_mode" in idx:
            op.drop_index("ix_posts_media_mode", table_name="posts")
        cols = _sqlite_column_names(bind, "posts")
        for col in ("ai_image_prompt", "media_storage_token", "image_url", "media_mode"):
            if col in cols:
                op.drop_column("posts", col)
    else:
        op.drop_index("ix_posts_media_mode", table_name="posts")
        op.drop_column("posts", "ai_image_prompt")
        op.drop_column("posts", "media_storage_token")
        op.drop_column("posts", "image_url")
        op.drop_column("posts", "media_mode")
