from fastapi import APIRouter, Depends, status

from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat_service import ChatService
from app.api.dependencies import get_chat_service

router = APIRouter()


@router.post("/chat", status_code=status.HTTP_200_OK, response_model=ChatResponse)
async def chat(
    request: ChatRequest, service: ChatService = Depends(get_chat_service)
) -> ChatResponse:

    return await service.process_chat(request)
