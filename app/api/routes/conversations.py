from uuid import UUID
from app.schemas.conversation import ConversationListResponse
from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_conversation_service
from app.services.conversation_service import ConversationService

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.get("/", response_model=ConversationListResponse)
async def list_conversations(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    service: ConversationService = Depends(get_conversation_service),
):
    return await service.list_conversations(offset=offset, limit=limit)


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: UUID,
    service: ConversationService = Depends(get_conversation_service),
):
    return await service.get_conversation(conversation_id)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: UUID,
    service: ConversationService = Depends(get_conversation_service),
):
    await service.delete_conversation(conversation_id)
