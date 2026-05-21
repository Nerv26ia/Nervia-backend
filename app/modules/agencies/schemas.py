from pydantic import BaseModel, ConfigDict
from datetime import datetime
from typing import Optional


class AgencyResponse(BaseModel):
    id: str
    name: str
    slug: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
