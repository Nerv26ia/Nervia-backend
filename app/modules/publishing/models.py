"""
Publication queue and audit models (Milestone 4).

ScheduledPublicationTask is the durable unit of work for automatic publishing.
Legacy scheduler.models.ScheduledPost remains for backward compatibility; new work
should use this module.
"""
from __future__ import annotations

import enum
import uuid

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from sqlalchemy.dialects.mysql import CHAR

from app.database import Base


class PublicationTaskStatus(str, enum.Enum):
    PENDING = "pending"
    QUEUED = "queued"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


def _enum_member_values(enum_cls: type[enum.Enum]) -> list[str]:
    """Persist enum .value strings (matches MySQL ENUM labels in migrations)."""
    return [m.value for m in enum_cls]


class PublishingActorType(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    WORKER = "worker"


class CampaignSocialAccount(Base):
    """Links a campaign to allowed client social accounts; optional default per platform."""

    __tablename__ = "campaign_social_accounts"

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    campaign_id = Column(CHAR(36), ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    social_account_id = Column(CHAR(36), ForeignKey("social_accounts.id"), nullable=False, index=True)
    platform = Column(String(50), nullable=False)
    is_default_for_platform = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    campaign = relationship("Campaign", back_populates="campaign_social_accounts")
    social_account = relationship("SocialAccount", back_populates="campaign_links")

    __table_args__ = (
        UniqueConstraint("campaign_id", "social_account_id", name="uq_campaign_social_account"),
    )


class ScheduledPublicationTask(Base):
    """One publish attempt: post + social account + schedule + lifecycle."""

    __tablename__ = "scheduled_publication_tasks"

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    campaign_id = Column(CHAR(36), ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    post_id = Column(CHAR(36), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True)
    social_account_id = Column(CHAR(36), ForeignKey("social_accounts.id"), nullable=False, index=True)

    scheduled_at = Column(DateTime(timezone=True), nullable=False, index=True)
    run_after = Column(DateTime(timezone=True), nullable=True, index=True)

    status = Column(
        Enum(
            PublicationTaskStatus,
            values_callable=_enum_member_values,
        ),
        default=PublicationTaskStatus.PENDING,
        nullable=False,
        index=True,
    )
    attempt_count = Column(Integer, default=0, nullable=False)
    max_attempts = Column(Integer, default=5, nullable=False)

    idempotency_key = Column(String(128), nullable=False, unique=True, index=True)
    last_error_code = Column(String(64), nullable=True)
    last_error_message = Column(String(512), nullable=True)

    locked_at = Column(DateTime(timezone=True), nullable=True)
    locked_by = Column(String(128), nullable=True)

    external_publication_id = Column(String(255), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    campaign = relationship("Campaign", back_populates="publication_tasks")
    post = relationship("Post", back_populates="publication_tasks")
    social_account = relationship("SocialAccount", back_populates="publication_tasks")

    execution_logs = relationship(
        "PublicationExecutionLog",
        back_populates="task",
        cascade="all, delete-orphan",
    )
    status_history = relationship(
        "PublishingStatusHistory",
        back_populates="task",
        cascade="all, delete-orphan",
    )


class PublicationExecutionLog(Base):
    """Technical record of each outbound provider attempt."""

    __tablename__ = "publication_execution_logs"

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    scheduled_publication_task_id = Column(
        CHAR(36),
        ForeignKey("scheduled_publication_tasks.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    post_id = Column(CHAR(36), ForeignKey("posts.id", ondelete="CASCADE"), nullable=True, index=True)
    attempt_number = Column(Integer, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    http_status = Column(Integer, nullable=True)
    provider_request_id = Column(String(255), nullable=True)
    external_publication_id = Column(String(255), nullable=True)
    error_code = Column(String(64), nullable=True)
    error_detail = Column(Text, nullable=True)
    audit_context = Column(JSON, nullable=True)

    task = relationship("ScheduledPublicationTask", back_populates="execution_logs")


class PublishingStatusHistory(Base):
    """Business audit trail for task status transitions."""

    __tablename__ = "publishing_status_history"

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    scheduled_publication_task_id = Column(
        CHAR(36),
        ForeignKey("scheduled_publication_tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status = Column(String(32), nullable=True)
    to_status = Column(String(32), nullable=False)
    reason = Column(String(255), nullable=True)
    actor_type = Column(
        Enum(PublishingActorType, values_callable=_enum_member_values),
        nullable=False,
        default=PublishingActorType.SYSTEM,
    )
    actor_user_id = Column(CHAR(36), ForeignKey("users.id"), nullable=True)
    extra_data = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    task = relationship("ScheduledPublicationTask", back_populates="status_history")
