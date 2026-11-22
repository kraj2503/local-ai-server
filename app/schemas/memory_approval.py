import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MemoryApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    content: str
    category: str
    importance: float
    reason: str
    status: str
    source_conversation_id: uuid.UUID | None
    memory_id: uuid.UUID | None
    created_at: datetime
    resolved_at: datetime | None


class MemoryApprovalActionResponse(BaseModel):
    approval: MemoryApprovalResponse
    message: str
