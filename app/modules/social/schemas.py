from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Optional, Dict, Any, List
from datetime import datetime
from app.modules.social.models import PlatformType


class SocialAccountBase(BaseModel):
    platform: PlatformType
    account_name: str = Field(..., min_length=1, max_length=255)


class SocialAccountCreate(SocialAccountBase):
    client_id: str = Field(..., description="Client UUID this account belongs to")
    access_token: str
    refresh_token: Optional[str] = None
    token_expires_at: Optional[datetime] = None
    scopes: Optional[list[str]] = None
    account_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class SocialAccountResponse(SocialAccountBase):
    id: str
    client_id: Optional[str] = None
    account_id: Optional[str] = None
    is_active: bool
    disconnected_at: Optional[datetime] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SocialAccountUpdate(BaseModel):
    """Partial update: reassign client, rename, toggle active, or rotate OAuth tokens."""

    client_id: Optional[str] = Field(None, description="Client UUID this account should belong to")
    account_name: Optional[str] = Field(None, min_length=1, max_length=255)
    account_id: Optional[str] = None
    is_active: Optional[bool] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_expires_at: Optional[datetime] = None
    scopes: Optional[List[str]] = None

    @model_validator(mode="after")
    def at_least_one_field(self):
        data = self.model_dump(exclude_unset=True)
        if not data:
            raise ValueError("At least one field must be provided for update")
        return self


class PostPublishRequest(BaseModel):
    post_id: str
    social_account_id: str
