import logging

from app.scheduler.registry import task_registry

logger = logging.getLogger(__name__)


@task_registry.register("log_message")
async def log_message(payload: dict):
    message = payload.get("message", "")

    logger.info("[SCHEDULED TASK] %s", message)

    return {
        "status": "completed",
        "message": message,
    }
