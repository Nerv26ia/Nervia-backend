"""Normalize posts.media_mode when image assets exist but mode is text_only / null.

One-time data fix: rows where media_storage_token or http(s) image_url is set but
media_mode is NULL or text_only would otherwise publish as caption-only on LinkedIn.
Sets media_mode to ai_image when ai_image_prompt is non-empty, else upload_image.

Downgrade: no-op (cannot safely restore prior text_only without a snapshot).
"""

from alembic import op
from sqlalchemy import text


revision = "n12_normalize_post_media"
down_revision = "n11_post_media_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "mysql":
        op.execute(
            text(
                """
                UPDATE posts
                SET media_mode = CASE
                    WHEN COALESCE(TRIM(ai_image_prompt), '') <> '' THEN 'ai_image'
                    ELSE 'upload_image'
                END
                WHERE (media_mode IS NULL OR LOWER(TRIM(media_mode)) = 'text_only')
                  AND (
                    COALESCE(TRIM(media_storage_token), '') <> ''
                    OR (
                        COALESCE(TRIM(image_url), '') <> ''
                        AND (
                            TRIM(image_url) LIKE 'https://%'
                            OR TRIM(image_url) LIKE 'http://%'
                        )
                    )
                  )
                """
            )
        )
    elif dialect == "sqlite":
        op.execute(
            text(
                """
                UPDATE posts
                SET media_mode = CASE
                    WHEN TRIM(COALESCE(ai_image_prompt, '')) <> '' THEN 'ai_image'
                    ELSE 'upload_image'
                END
                WHERE (media_mode IS NULL OR LOWER(TRIM(COALESCE(media_mode, ''))) = 'text_only')
                  AND (
                    TRIM(COALESCE(media_storage_token, '')) <> ''
                    OR (
                        TRIM(COALESCE(image_url, '')) <> ''
                        AND (
                            TRIM(image_url) LIKE 'https://%'
                            OR TRIM(image_url) LIKE 'http://%'
                        )
                    )
                  )
                """
            )
        )
    else:
        op.execute(
            text(
                """
                UPDATE posts
                SET media_mode = CASE
                    WHEN TRIM(COALESCE(ai_image_prompt, '')) <> '' THEN 'ai_image'
                    ELSE 'upload_image'
                END
                WHERE (media_mode IS NULL OR LOWER(TRIM(COALESCE(media_mode, ''))) = 'text_only')
                  AND (
                    TRIM(COALESCE(media_storage_token, '')) <> ''
                    OR (
                        TRIM(COALESCE(image_url, '')) <> ''
                        AND (
                            TRIM(image_url) LIKE 'https://%'
                            OR TRIM(image_url) LIKE 'http://%'
                        )
                    )
                  )
                """
            )
        )


def downgrade() -> None:
    """Data migration is not reversible without storing previous media_mode values."""
    pass
