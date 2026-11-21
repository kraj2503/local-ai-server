from enum import StrEnum

from pydantic import BaseModel, Field


class MemoryDecision(StrEnum):
    SAVE = "save"
    ASK = "ask"
    BLOCK = "block"


class MemoryCandidate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    category: str = Field(default="general", max_length=50)
    importance: float = Field(default=0.5, ge=0, le=1)
    decision: MemoryDecision
    reason: str = Field(default="", max_length=500)


class MemoryExtractionResult(BaseModel):
    candidates: list[MemoryCandidate] = Field(default_factory=list)
