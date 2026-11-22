import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_settings
from app.core.config import Settings
from app.db.session import get_db_session
from app.schemas.memory_approval import (
    MemoryApprovalResponse,
    MemoryApprovalActionResponse,
)
from app.services.memory_approval_service import MemoryApprovalService
from app.services.exceptions import (
    MemoryApprovalNotFoundError,
    MemoryApprovalAlreadyResolvedError,
)

router = APIRouter(prefix="/memory-approvals", tags=["Memory Approvals"])


def get_approval_service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
):
    return MemoryApprovalService(session, settings)


@router.get("", response_model=list[MemoryApprovalResponse])
async def list_pending_approvals(
    service: MemoryApprovalService = Depends(get_approval_service),
):
    return await service.list_pending()


@router.get("/{approval_id}", response_model=MemoryApprovalResponse)
async def get_approval(
    approval_id: uuid.UUID,
    service: MemoryApprovalService = Depends(get_approval_service),
):
    try:
        return await service.get_request(approval_id)
    except MemoryApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{approval_id}/approve", response_model=MemoryApprovalActionResponse)
async def approve_memory(
    approval_id: uuid.UUID,
    service: MemoryApprovalService = Depends(get_approval_service),
):
    try:
        approval = await service.approve(approval_id)
        return {
            "approval": approval,
            "message": "Memory approved and processed.",
        }
    except MemoryApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MemoryApprovalAlreadyResolvedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{approval_id}/reject", response_model=MemoryApprovalActionResponse)
async def reject_memory(
    approval_id: uuid.UUID,
    service: MemoryApprovalService = Depends(get_approval_service),
):
    try:
        approval = await service.reject(approval_id)
        return {
            "approval": approval,
            "message": "Memory approval request rejected.",
        }
    except MemoryApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MemoryApprovalAlreadyResolvedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
