from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.models.story_studio_run import StoryStudioRun
from app.db.session import get_db_session
from app.story_studio.services import animatic_service

router = APIRouter(
    prefix="/pwa/story-studio",
    tags=["Story Studio Animatic"],
    dependencies=[Depends(require_pwa_session)],
)


@router.post("/runs/{run_id}/animatic", status_code=202)
async def create_run_animatic(
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    run = await session.get(StoryStudioRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Story Studio run not found.")
    if run.status not in {"awaiting_review", "succeeded"} or not run.output:
        raise HTTPException(status_code=409, detail="The story package must finish generation before rendering.")
    package = dict(run.output)
    package["aspect_ratio"] = (run.request or {}).get("aspect_ratio", "9:16")
    package["visual_style"] = (run.request or {}).get("visual_style", "cinematic stylized 3D animation")
    try:
        job_id = animatic_service.create_animatic_job(package)
    except animatic_service.AnimaticError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background_tasks.add_task(animatic_service.render_animatic, job_id)
    return animatic_service.get_animatic_status(job_id)


@router.get("/animatics/{job_id}")
async def get_animatic_job(job_id: str):
    try:
        status = animatic_service.get_animatic_status(job_id)
    except animatic_service.AnimaticError as exc:
        raise HTTPException(status_code=404, detail="Animatic not found.") from exc
    if status is None:
        raise HTTPException(status_code=404, detail="Animatic not found.")
    return status


@router.get("/animatics/{job_id}/video")
async def download_animatic(job_id: str):
    try:
        path = animatic_service.get_animatic_video(job_id)
    except animatic_service.AnimaticError as exc:
        raise HTTPException(status_code=404, detail="Animatic not found.") from exc
    if path is None:
        raise HTTPException(status_code=404, detail="Animatic video is not ready.")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"story-studio-{job_id}.mp4",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/animatics/{job_id}/shots/{shot_number}")
async def get_animatic_shot(job_id: str, shot_number: int):
    try:
        path = animatic_service.get_animatic_shot_image(job_id, shot_number)
    except animatic_service.AnimaticError as exc:
        raise HTTPException(status_code=404, detail="Animatic shot not found.") from exc
    if path is None:
        raise HTTPException(status_code=404, detail="Generated shot image is not ready.")
    return FileResponse(
        path,
        media_type="image/png",
        filename=f"story-studio-{job_id}-shot-{shot_number}.png",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
from pydantic import BaseModel, Field
from app.db.models.story_studio import StoryStudioEpisode

class AttachAnimaticRequest(BaseModel):
    job_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-fA-F0-9]{32}$")

@router.post("/episodes/{episode_id}/animatic")
async def attach_episode_animatic(
    episode_id: uuid.UUID,
    payload: AttachAnimaticRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    """Explicitly associate an existing animatic job with an episode."""
    verify_same_origin(request)
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")
    try:
        status = animatic_service.get_animatic_status(payload.job_id)
    except animatic_service.AnimaticError as exc:
        raise HTTPException(status_code=404, detail="Animatic not found.") from exc
    if not status or status.get("status") != "succeeded":
        raise HTTPException(status_code=409, detail="Only a successfully completed animatic can be attached.")
    if not animatic_service.get_animatic_video(payload.job_id):
        raise HTTPException(status_code=409, detail="Animatic video is not available.")
    episode.animatic_job_id = payload.job_id
    await session.commit()
    await session.refresh(episode)
    return {"episode_id": str(episode.id), "animatic_job_id": episode.animatic_job_id}
