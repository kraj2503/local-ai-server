from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class ReconciliationAction(StrEnum):
    DUPLICATE = "duplicate"
    UPDATE = "update"
    INDEPENDENT = "independent"


class MemoryReconciliation(BaseModel):
    action: ReconciliationAction
    target_memory_id: UUID | None = None
    reason: str = Field(default="", max_length=500)
