from fastapi import APIRouter
from app.api.routes import chat, conversations,memories, memory_approval, schedular, notifications
from app.core.config import get_settings

settings = get_settings()
router = APIRouter(prefix=settings.api_v1_prefix)

router.include_router(chat.router)
router.include_router(conversations.router)
router.include_router(memories.router)
router.include_router(memory_approval.router)
router.include_router(schedular.router)
router.include_router(notifications.router)
