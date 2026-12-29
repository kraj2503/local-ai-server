import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import health
from app.api import router
from app.core.config import get_settings
from app.db.session import get_session_factory, close_database
from app.providers.exceptions import LLMProviderError
from app.services.exceptions import ConversationNotFoundError
from app.scheduler.worker import SchedulerWorker
from app.notifications.worker import NotificationWorker
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from app.api.routes import pwa, job_assistant
from app.api.routes import job_assistant_discovery
from app.api.routes import smart_home
from app.api.routes import resume_manager
from app.api.routes import story_studio
from app.api.routes import story_studio_animatic
from app.api.routes import cutout_tales
from app.job_assistant.scheduling import ensure_default_discovery_schedule
from app.services.resume_manager_worker import ResumeManagerWorker

# Importing this module registers the available task handlers.
import app.scheduler.tasks  # noqa: F401
import app.scheduler.story_studio_tasks  # noqa: F401
import app.job_assistant.tasks  # noqa: F401


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting application...")

    try:
        created = await ensure_default_discovery_schedule(
            get_session_factory(), settings
        )
        if created:
            logger.info("Created default four-times-daily job discovery schedule.")
    except Exception:
        logger.exception("Could not ensure the default job discovery schedule.")

    worker = SchedulerWorker(
        session_factory=get_session_factory(),
        poll_interval=5,
        lease_seconds=600,
        batch_size=20,
    )
    notification_worker = NotificationWorker(
        session_factory=get_session_factory(),
        poll_interval=settings.notification_poll_interval,
        batch_size=20,
    )

    notification_task = asyncio.create_task(
        notification_worker.run_forever()
    )

    app.state.notification_worker = notification_worker

    logger.info("Notification worker launched.")
    worker_task = asyncio.create_task(worker.run_forever())

    app.state.scheduler_worker = worker

    resume_manager_worker = ResumeManagerWorker(session_factory=get_session_factory())
    resume_manager_task = asyncio.create_task(resume_manager_worker.run_forever())
    app.state.resume_manager_worker = resume_manager_worker
    logger.info("Resume Manager worker launched.")

    logger.info("Scheduler worker launched.")

    try:
        yield

    finally:
        logger.info("Shutting down application...")

        resume_manager_worker.stop()
        await resume_manager_task
        worker.stop()
        await worker_task
        notification_worker.stop()
        await notification_task
        await close_database()

        logger.info("Application shutdown complete.")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Local LLM inference and LangGraph orchestration API",
    lifespan=lifespan,
)


app.include_router(health.router)
app.include_router(router.router)
app.include_router(pwa.router)
app.include_router(job_assistant.router)
app.include_router(job_assistant_discovery.router)
app.include_router(smart_home.router)
app.include_router(resume_manager.router)
app.include_router(story_studio.router)
app.include_router(story_studio_animatic.router)
app.include_router(cutout_tales.router)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
WEB_DIR.mkdir(parents=True, exist_ok=True)

# Keep this last: the root static mount must not intercept API routes.
app.mount(
    "/",
    StaticFiles(directory=str(WEB_DIR), html=True),
    name="pwa",
)


@app.exception_handler(LLMProviderError)
async def llm_provider_exception_handler(
    request: Request,
    exc: LLMProviderError,
):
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
        content={
            "error": "Conversation_not_found",
            "message": str(exc),
        },
    )
