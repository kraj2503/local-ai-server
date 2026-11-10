from uuid import UUID

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=10000)
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)

class ChatResponse(BaseModel):
    conversation_id: UUID
    message: str
    model: str
    status: str
