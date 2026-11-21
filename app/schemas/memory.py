from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    category: str = Field(default="general", max_length=50)
    importance: float = Field(default=0.5, ge=0, le=1)
    source_conversation_id: UUID | None = None

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Memory content cannot be empty.")
        return value


class MemoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    content: str
    category: str
    importance: float
    source_conversation_id: UUID | None
    created_at: datetime
    updated_at: datetime


class MemorySearchItem(BaseModel):
    memory: MemoryResponse
    similarity: float


class MemorySearchResponse(BaseModel):
    results: list[MemorySearchItem]
    total: int


class MemoryDeleteResponse(BaseModel):
    deleted: bool
