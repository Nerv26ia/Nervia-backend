from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import datetime
from app.modules.scheduler.models import ScheduledPostStatus


class ScheduledPostBase(BaseModel):
    post_id: str
    social_account_id: str
    scheduled_at: datetime


class ScheduledPostCreate(ScheduledPostBase):
    pass


class ScheduledPostResponse(ScheduledPostBase):
    id: str
    status: ScheduledPostStatus
    published_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime
    
    model_config = ConfigDict(from_attributes=True)
