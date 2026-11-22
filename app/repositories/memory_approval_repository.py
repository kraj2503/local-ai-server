import uuid

from sqlalchemy import select,func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.memory_approval import MemoryApproval


class MemoryApprovalRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        content: str,
        category: str = "general",
        importance: float = 0.5,
        reason: str = "",
        source_conversation_id: uuid.UUID | None = None,
    ) -> MemoryApproval:
        approval = MemoryApproval(
            content=content,
            category=category,
            importance=importance,
            reason=reason,
            source_conversation_id=source_conversation_id,
        )

        self.session.add(approval)
        await self.session.flush()

        return approval


    async def get_by_id(
        self,
        approval_id: uuid.UUID,
        *,
        for_update: bool = False,
    ):
        statement = select(MemoryApproval).where(MemoryApproval.id == approval_id)

        if for_update:
            statement = statement.with_for_update()

        result = await self.session.execute(statement)
        return result.scalar_one_or_none()


    async def resolve(
        self,
        approval_id: uuid.UUID,
        *,
        status: str,
        memory_id: uuid.UUID | None = None,
    ):
        if status not in ("approved", "rejected"):
            raise ValueError("Invalid approval status.")

        approval = await self.get_by_id(
            approval_id,
            for_update=True,
        )

        if approval is None or approval.status != "pending":
            return None

        approval.status = status
        approval.memory_id = memory_id
        approval.resolved_at = func.now()

        await self.session.flush()
        return approval
