"""Milestone 4 Phase A: publishing foundation (tasks, OAuth storage, destinations).

Revision ID: m4a_pub1c2f3g4h5
Revises: f1a2b3c4d5e6
Create Date: 2026-03-27

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "m4a_pub1c2f3g4h5"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


publication_task_status = sa.Enum(
    "pending",
    "queued",
    "publishing",
    "published",
    "failed",
    "paused",
    "cancelled",
    name="publicationtaskstatus",
)

publishing_actor_type = sa.Enum(
    "system",
    "user",
    "worker",
    name="publishingactortype",
)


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
          'PAUSED',
          'CANCELED',
          'PUBLISHED',
          'PUBLISH_FAILED'
        ) NOT NULL
        """
    )

    op.add_column(
        "social_accounts",
        sa.Column("client_id", mysql.CHAR(length=36), nullable=True),
    )
    op.add_column(
        "social_accounts",
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_social_accounts_client_id",
        "social_accounts",
        "clients",
        ["client_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_social_accounts_client_id", "social_accounts", ["client_id"])

    op.add_column(
        "posts",
        sa.Column("social_account_id", mysql.CHAR(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_posts_social_account_id",
        "posts",
        "social_accounts",
        ["social_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_posts_social_account_id", "posts", ["social_account_id"])

    publication_task_status.create(op.get_bind(), checkfirst=True)
    publishing_actor_type.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "oauth_connections",
        sa.Column("id", mysql.CHAR(length=36), nullable=False),
        sa.Column("tenant_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("social_account_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scopes", sa.JSON(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["social_account_id"], ["social_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("social_account_id"),
    )
    op.create_index("ix_oauth_connections_tenant_id", "oauth_connections", ["tenant_id"])
    op.create_index("ix_oauth_connections_access_expires_at", "oauth_connections", ["access_expires_at"])

    op.create_table(
        "campaign_social_accounts",
        sa.Column("id", mysql.CHAR(length=36), nullable=False),
        sa.Column("tenant_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("campaign_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("social_account_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("platform", sa.String(length=50), nullable=False),
        sa.Column("is_default_for_platform", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["social_account_id"], ["social_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "social_account_id", name="uq_campaign_social_account"),
    )
    op.create_index("ix_csa_tenant_id", "campaign_social_accounts", ["tenant_id"])
    op.create_index("ix_csa_campaign_id", "campaign_social_accounts", ["campaign_id"])
    op.create_index("ix_csa_social_account_id", "campaign_social_accounts", ["social_account_id"])

    op.create_table(
        "scheduled_publication_tasks",
        sa.Column("id", mysql.CHAR(length=36), nullable=False),
        sa.Column("tenant_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("campaign_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("post_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("social_account_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            publication_task_status,
            nullable=False,
            server_default="pending",
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.String(length=512), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("external_publication_id", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["social_account_id"], ["social_accounts.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_spt_tenant_status_scheduled", "scheduled_publication_tasks", ["tenant_id", "status", "scheduled_at"])
    op.create_index("ix_spt_tenant_status_run_after", "scheduled_publication_tasks", ["tenant_id", "status", "run_after"])
    op.create_index("ix_spt_post_id", "scheduled_publication_tasks", ["post_id"])
    op.create_index("ix_spt_campaign_id", "scheduled_publication_tasks", ["campaign_id"])

    op.create_table(
        "publication_execution_logs",
        sa.Column("id", mysql.CHAR(length=36), nullable=False),
        sa.Column("tenant_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("scheduled_publication_task_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("provider_request_id", sa.String(length=255), nullable=True),
        sa.Column("external_publication_id", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["scheduled_publication_task_id"],
            ["scheduled_publication_tasks.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pel_tenant_task", "publication_execution_logs", ["tenant_id", "scheduled_publication_task_id"])

    op.create_table(
        "publishing_status_history",
        sa.Column("id", mysql.CHAR(length=36), nullable=False),
        sa.Column("tenant_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("scheduled_publication_task_id", mysql.CHAR(length=36), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("actor_type", publishing_actor_type, nullable=False, server_default="system"),
        sa.Column("actor_user_id", mysql.CHAR(length=36), nullable=True),
        sa.Column("extra_data", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["scheduled_publication_task_id"],
            ["scheduled_publication_tasks.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_psh_tenant_task", "publishing_status_history", ["tenant_id", "scheduled_publication_task_id"])


def downgrade() -> None:
    op.execute(
        "UPDATE posts SET status = 'SCHEDULED' WHERE status IN ('PUBLISHED', 'PUBLISH_FAILED')"
    )

    op.drop_table("publishing_status_history")
    op.drop_table("publication_execution_logs")
    op.drop_table("scheduled_publication_tasks")
    op.drop_table("campaign_social_accounts")
    op.drop_table("oauth_connections")

    op.drop_index("ix_posts_social_account_id", table_name="posts")
    op.drop_constraint("fk_posts_social_account_id", "posts", type_="foreignkey")
    op.drop_column("posts", "social_account_id")

    op.drop_index("ix_social_accounts_client_id", table_name="social_accounts")
    op.drop_constraint("fk_social_accounts_client_id", "social_accounts", type_="foreignkey")
    op.drop_column("social_accounts", "disconnected_at")
    op.drop_column("social_accounts", "client_id")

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
          'CANCELED'
        ) NOT NULL
        """
    )

    publication_task_status.drop(op.get_bind(), checkfirst=True)
    publishing_actor_type.drop(op.get_bind(), checkfirst=True)
