from sqlalchemy import Column, String, DateTime, ForeignKey, JSON, Enum, Boolean, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from sqlalchemy.dialects.mysql import CHAR
import enum
import uuid
from app.database import Base


class PlatformType(str, enum.Enum):
    LINKEDIN = "linkedin"
    INSTAGRAM = "instagram"


class SocialAccount(Base):
    __tablename__ = "social_accounts"

    id = Column(CHAR(36), primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    client_id = Column(CHAR(36), ForeignKey("clients.id"), nullable=True, index=True)
    platform = Column(Enum(PlatformType), nullable=False)
    account_name = Column(String(255), nullable=False)
    account_id = Column(String(255))  # Platform-specific account ID (e.g. IG user id)
    # Legacy plaintext tokens (deprecated — prefer OAuthConnection)
    access_token = Column(Text)
    refresh_token = Column(Text)
    token_expires_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True, nullable=False)
    disconnected_at = Column(DateTime(timezone=True), nullable=True)
    extra_data = Column("metadata", JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    client = relationship("Client", back_populates="social_accounts")
    oauth_connection = relationship(
        "OAuthConnection",
        back_populates="social_account",
        uselist=False,
        cascade="all, delete-orphan",
    )
    campaign_links = relationship(
        "CampaignSocialAccount",
        back_populates="social_account",
        cascade="all, delete-orphan",
    )
    publication_tasks = relationship(
        "ScheduledPublicationTask",
        back_populates="social_account",
    )


class OAuthConnection(Base):
    """Encrypted OAuth tokens for a social account (Milestone 4)."""

    __tablename__ = "oauth_connections"

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(CHAR(36), ForeignKey("tenants.id"), nullable=False, index=True)
    social_account_id = Column(
        CHAR(36),
        ForeignKey("social_accounts.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    provider = Column(String(50), nullable=False)  # linkedin | meta | instagram
    encrypted_access_token = Column(Text, nullable=False)
    encrypted_refresh_token = Column(Text, nullable=True)
    access_expires_at = Column(DateTime(timezone=True), nullable=True, index=True)
    refresh_expires_at = Column(DateTime(timezone=True), nullable=True)
    scopes = Column(JSON, nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    social_account = relationship("SocialAccount", back_populates="oauth_connection")
