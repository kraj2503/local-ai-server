from uuid import UUID

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=10000)
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)


class MemoryApprovalRequest(BaseModel):
    id: UUID
    content: str
    category: str
    importance: float = Field(default=0.5, ge=0, le=1)
    reason: str = ""



class ChatResponse(BaseModel):
    conversation_id: UUID
    message: str
    model: str
    status: str
    memories_saved: int = 0
    memory_approval_requests: list[MemoryApprovalRequest] = Field(default_factory=list)
