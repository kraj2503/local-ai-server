from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class NotificationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1)
    category: str = "general"
    priority: str = "normal"
    data: dict = Field(default_factory=dict)


class NotificationResponse(BaseModel):
    id: UUID
    title: str
    body: str
    category: str
    priority: str
    data: dict
    created_at: datetime
    read_at: datetime | None

    model_config = {"from_attributes": True}
