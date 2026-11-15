from fastapi import FastAPI
from .api.routes import health
from .api.routes.dependencies import get_query_token
from .api import router
from app.core.config import get_settings
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.providers.exceptions import LLMProviderError
from app.services.exceptions import ConversationNotFoundError

settings = get_settings()

app = FastAPI(
    # dependencies=[Depends(get_query_token)]
    title=settings.app_name,
    version=settings.app_version,
    description="Local LLM inference and LangGraph orchestration API",
)


app.include_router(health.router)
app.include_router(router.router)


@app.exception_handler(LLMProviderError)
async def llm_provider_exception_handler(request: Request, exc: LLMProviderError):
    return JSONResponse(
        status_code=502,
        content={
            "error": "llm_provider_error",
            "message": "The AI provider failed to process your request.",
        },
    )


@app.exception_handler(ConversationNotFoundError)
async def conversation_not_found_handler(
    request: Request,
    exc: ConversationNotFoundError,
):
    return JSONResponse(
        status_code=404,
        content={"error": "Conversation_not_found", "message": str(exc)},
    )
