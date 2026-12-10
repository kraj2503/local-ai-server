from app.core.config import get_settings
from app.db.session import get_session_factory
from app.scheduler.registry import task_registry
from app.job_assistant.discovery_service import JobDiscoveryService
from app.job_assistant.reporting import deliver_discovery_report


@task_registry.register("job_discovery")
async def run_job_discovery(payload: dict):
    settings = get_settings()
    max_candidates = payload.get("max_candidates", payload.get("max_jobs", settings.job_discovery_max_jobs))
    session_factory = get_session_factory()
    async with session_factory() as session:
        result = await JobDiscoveryService(session).run(
            max_candidates=int(max_candidates),
            trigger="scheduled",
        )
        await deliver_discovery_report(session, result)
        if result.status == "failed":
            details = "; ".join(result.errors or [])
            raise RuntimeError(details or "Scheduled job discovery failed.")
        return (
            f"Job discovery {result.status}: "
            f"{result.inserted_count} new, {result.updated_count} updated, "
            f"{result.duplicate_count} duplicates, {result.rejected_count} rejected."
        )
