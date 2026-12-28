from app.scheduler.registry import task_registry
from app.db.session import get_session_factory
from app.story_studio.services.generation_service import StoryStudioGenerationService


@task_registry.register("story_studio_generate")
async def story_studio_generate(payload: dict):
    run_id = payload.get("run_id")
    if not run_id:
        raise ValueError("Story Studio task is missing run_id.")
    service = StoryStudioGenerationService(get_session_factory())
    return await service.execute(__import__("uuid").UUID(str(run_id)))
