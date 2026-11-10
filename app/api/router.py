from fastapi import APIRouter
from .routes import chat, health
from app.api.routes import chat, health
from app.core.config import get_settings


settings = get_settings()
router = APIRouter(prefix=settings.api_v1_prefix)

router.include_router(chat.router)
