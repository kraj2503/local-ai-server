from fastapi import FastAPI
from .api.routes import health
from .api.routes.dependencies import get_query_token
from .api import router
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(
    # dependencies=[Depends(get_query_token)]
    title=settings.app_name,
    version=settings.app_version,
    description="Local LLM inference and LangGraph orchestration API",
)


app.include_router(health.router)
app.include_router(router.router)
