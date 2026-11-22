from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1)
    auth: str = Field(min_length=1)


class PushSubscriptionCreate(BaseModel):
    device_name: str = Field(min_length=1, max_length=100)
    platform: str = "desktop"
    endpoint: HttpUrl
    keys: PushKeys
    user_agent: str | None = None


class PushSubscriptionResponse(BaseModel):
    id: UUID
    device_name: str
    platform: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}
