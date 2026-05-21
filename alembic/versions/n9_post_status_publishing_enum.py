"""Add publishing to posts.status enum (Checkpoint 9).

Revision ID: n9_post_status_publishing
Revises: m4a_pub1c2f3g4h5
Create Date: 2026-04-14
"""

from alembic import op

revision = "n9_post_status_publishing"
down_revision = "m4a_pub1c2f3g4h5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE posts
        MODIFY COLUMN status ENUM(
          'GENERATED',
          'EDITED',
          'READY_FOR_FINAL_REVIEW',
          'APPROVED_FINAL',
          'SCHEDULED',
          'PUBLISHING',
          'PAUSED',
          'CANCELED',
          'PUBLISHED',
          'PUBLISH_FAILED'
        ) NOT NULL
        """
    )


def downgrade() -> None:
    op.execute(
        "UPDATE posts SET status = 'SCHEDULED' WHERE status = 'PUBLISHING'"
    )
    op.execute(
        """
        ALTER TABLE posts
        MODIFY COLUMN status ENUM(
          'GENERATED',
          'EDITED',
          'READY_FOR_FINAL_REVIEW',
          'APPROVED_FINAL',
          'SCHEDULED',
          'PAUSED',
          'CANCELED',
          'PUBLISHED',
          'PUBLISH_FAILED'
        ) NOT NULL
        """
    )
