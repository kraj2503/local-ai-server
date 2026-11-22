import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.repositories.memory_approval_repository import (
    MemoryApprovalRepository,
)
from app.services.memory_service import MemoryService
from app.services.exceptions import (
    MemoryApprovalNotFoundError,
    MemoryApprovalAlreadyResolvedError,
)


class MemoryApprovalService:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.repository = MemoryApprovalRepository(session)
        self.memory_service = MemoryService(session, settings)

    async def list_pending(self):
        return await self.repository.list_pending()

    async def get_request(self, approval_id: uuid.UUID):
        approval = await self.repository.get_by_id(approval_id)

        if approval is None:
            raise MemoryApprovalNotFoundError("Memory approval request does not exist.")

        return approval

    async def approve(self, approval_id: uuid.UUID):
        try:
            # Lock the row so concurrent requests cannot approve it twice.
            approval = await self.repository.get_by_id(
                approval_id,
                for_update=True,
            )

            if approval is None:
                raise MemoryApprovalNotFoundError(
                    "Memory approval request does not exist."
                )

            if approval.status != "pending":
                raise MemoryApprovalAlreadyResolvedError(
                    "Memory approval request has already been resolved."
                )

            # Do not commit here. The approval and memory must be atomic.
            memory = await self.memory_service.save_memory(
                approval.content,
                category=approval.category,
                importance=approval.importance,
                source_conversation_id=approval.source_conversation_id,
                commit=False,
            )

            resolved = await self.repository.resolve(
                approval.id,
                status="approved",
                memory_id=memory.id,
            )

            if resolved is None:
                raise MemoryApprovalAlreadyResolvedError(
                    "Memory approval request has already been resolved."
                )

            # Commit both operations together.
            await self.session.commit()
            await self.session.refresh(resolved)

            return resolved

        except Exception:
            await self.session.rollback()
            raise

    async def reject(self, approval_id: uuid.UUID):
        try:
            # resolve() must lock the row before changing its status.
            approval = await self.repository.resolve(
                approval_id,
                status="rejected",
            )

            if approval is None:
                existing = await self.repository.get_by_id(approval_id)

                if existing is None:
                    raise MemoryApprovalNotFoundError(
                        "Memory approval request does not exist."
                    )

                raise MemoryApprovalAlreadyResolvedError(
                    "Memory approval request has already been resolved."
                )

            await self.session.commit()
            await self.session.refresh(approval)

            return approval

        except Exception:
            await self.session.rollback()
            raise
