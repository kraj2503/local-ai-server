from __future__ import annotations

import re
import uuid
import wave
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.models.story_studio import StoryStudioEpisode, StoryStudioProject
from app.db.session import get_db_session
from app.schemas.story_studio import (
    EpisodeCreate,
    EpisodeNarrationResponse,
    EpisodeResponse,
    EpisodeUpdate,
    NarrationRequest,
    NarrationResponse,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
)
from app.services import story_studio_voice_service


router = APIRouter(
    prefix="/pwa/story-studio",
    tags=["Story Studio"],
    dependencies=[Depends(require_pwa_session)],
)


def _audio_metadata(path: Path) -> tuple[float, int, int]:
    try:
        with wave.open(str(path), "rb") as audio:
            sample_rate = audio.getframerate()
            channels = audio.getnchannels()
            duration = audio.getnframes() / sample_rate
            return duration, sample_rate, channels
    except (OSError, wave.Error, ZeroDivisionError) as exc:
        raise HTTPException(
            status_code=500,
            detail="Generated narration is not a valid WAV file.",
        ) from exc


@router.get("/projects", response_model=list[ProjectResponse])
async def list_projects(session: AsyncSession = Depends(get_db_session)):
    result = await session.scalars(
        select(StoryStudioProject).order_by(StoryStudioProject.updated_at.desc())
    )
    return list(result.all())


@router.post("/projects", response_model=ProjectResponse, status_code=201)
async def create_project(
    payload: ProjectCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    project = StoryStudioProject(**payload.model_dump())
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return project


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    project = await session.get(StoryStudioProject, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Story Studio project not found.")
    return project


@router.patch("/projects/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    project = await session.get(StoryStudioProject, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Story Studio project not found.")

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, key, value)

    await session.commit()
    await session.refresh(project)
    return project


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(
    project_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    project = await session.get(StoryStudioProject, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Story Studio project not found.")

    await session.delete(project)
    await session.commit()


@router.get(
    "/projects/{project_id}/episodes",
    response_model=list[EpisodeResponse],
)
async def list_episodes(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    project = await session.get(StoryStudioProject, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Story Studio project not found.")

    result = await session.scalars(
        select(StoryStudioEpisode)
        .where(StoryStudioEpisode.project_id == project_id)
        .order_by(StoryStudioEpisode.created_at.asc())
    )
    return list(result.all())


@router.post(
    "/projects/{project_id}/episodes",
    response_model=EpisodeResponse,
    status_code=201,
)
async def create_episode(
    project_id: uuid.UUID,
    payload: EpisodeCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    project = await session.get(StoryStudioProject, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Story Studio project not found.")

    episode = StoryStudioEpisode(
        project_id=project_id,
        **payload.model_dump(),
    )
    session.add(episode)
    await session.commit()
    await session.refresh(episode)
    return episode


@router.get("/episodes/{episode_id}", response_model=EpisodeResponse)
async def get_episode(
    episode_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")
    return episode


@router.patch("/episodes/{episode_id}", response_model=EpisodeResponse)
async def update_episode(
    episode_id: uuid.UUID,
    payload: EpisodeUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(episode, key, value)

    await session.commit()
    await session.refresh(episode)
    return episode


@router.delete("/episodes/{episode_id}", status_code=204)
async def delete_episode(
    episode_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")

    await session.delete(episode)
    await session.commit()


@router.post("/narrations", response_model=NarrationResponse)
async def create_narration(
    payload: NarrationRequest,
    request: Request,
):
    verify_same_origin(request)

    try:
        result = await story_studio_voice_service.generate_narration(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except story_studio_voice_service.VoiceGenerationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    duration, sample_rate, channels = _audio_metadata(result.audio_path)
    narration_id = result.raw_audio_path.name.removesuffix("_piper.wav")

    return NarrationResponse(
        id=narration_id,
        duration_seconds=round(duration, 3),
        sample_rate_hz=sample_rate,
        channels=channels,
        pitch_semitones=result.pitch_semitones,
        speed=result.speed,
        audio_url=f"/pwa/story-studio/narrations/{narration_id}/final",
        raw_audio_url=f"/pwa/story-studio/narrations/{narration_id}/raw",
    )




@router.post(
    "/episodes/{episode_id}/narrations",
    response_model=EpisodeNarrationResponse,
)
async def create_episode_narration(
    episode_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)

    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(
            status_code=404,
            detail="Story Studio episode not found.",
        )

    if not episode.narration_text or not episode.narration_text.strip():
        raise HTTPException(
            status_code=422,
            detail="Save narration text for this episode before generating audio.",
        )

    try:
        result = await story_studio_voice_service.generate_narration(
            episode.narration_text
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except story_studio_voice_service.VoiceGenerationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    duration, sample_rate, channels = _audio_metadata(result.audio_path)
    narration_id = result.raw_audio_path.name.removesuffix("_piper.wav")

    episode.narration_id = narration_id
    episode.narration_duration_seconds = round(duration, 3)
    episode.narration_sample_rate_hz = sample_rate
    episode.narration_channels = channels
    episode.narration_pitch_semitones = result.pitch_semitones
    episode.narration_speed = result.speed

    await session.commit()
    await session.refresh(episode)

    return EpisodeNarrationResponse(
        episode_id=episode.id,
        id=narration_id,
        duration_seconds=round(duration, 3),
        sample_rate_hz=sample_rate,
        channels=channels,
        pitch_semitones=result.pitch_semitones,
        speed=result.speed,
        audio_url=f"/pwa/story-studio/narrations/{narration_id}/final",
        raw_audio_url=f"/pwa/story-studio/narrations/{narration_id}/raw",
    )


@router.get("/narrations/{narration_id}/{track}")
async def download_narration(narration_id: str, track: str):
    if not re.fullmatch(r"[0-9a-f]{32}", narration_id):
        raise HTTPException(status_code=404, detail="Narration not found.")

    if track not in {"raw", "final"}:
        raise HTTPException(status_code=404, detail="Narration track not found.")

    suffix = "_piper.wav" if track == "raw" else "_narration.wav"
    root = story_studio_voice_service._storage_root()
    path = (root / f"{narration_id}{suffix}").resolve()

    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Narration file not found.")

    return FileResponse(
        path,
        media_type="audio/wav",
        filename=f"story-{narration_id}-{track}.wav",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# Durable generation runs -----------------------------------------------------
from datetime import datetime, timezone
from app.db.models.story_studio_run import StoryStudioRun
from app.db.models.scheduled_job import ScheduledJob
from app.schemas.story_studio_generation import (
    StoryStudioRunCreate,
    StoryStudioRunResponse,
)


@router.post(
    "/episodes/{episode_id}/runs",
    response_model=StoryStudioRunResponse,
    status_code=202,
)
async def create_generation_run(
    episode_id: uuid.UUID,
    payload: StoryStudioRunCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")

    run = StoryStudioRun(
        project_id=episode.project_id,
        episode_id=episode.id,
        mode=payload.mode,
        status="queued",
        current_stage="queued",
        request=payload.model_dump(),
    )
    session.add(run)
    await session.flush()
    job = ScheduledJob(
        name=f"Story Studio generation: {episode.title}",
        description="Generate and validate a Story Studio script and storyboard.",
        task_type="story_studio_generate",
        payload={"run_id": str(run.id)},
        schedule_type="once",
        scheduled_at=datetime.now(timezone.utc),
        timezone="UTC",
        is_active=True,
        next_run_at=datetime.now(timezone.utc),
        max_retries=2,
        retry_delay_seconds=30,
    )
    session.add(job)
    await session.commit()
    await session.refresh(run)
    return run


@router.get("/runs/{run_id}", response_model=StoryStudioRunResponse)
async def get_generation_run(
    run_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    run = await session.get(StoryStudioRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Story Studio run not found.")
    return run


@router.get(
    "/episodes/{episode_id}/runs",
    response_model=list[StoryStudioRunResponse],
)
async def list_generation_runs(
    episode_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    episode = await session.get(StoryStudioEpisode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Story Studio episode not found.")
    result = await session.scalars(
        select(StoryStudioRun)
        .where(StoryStudioRun.episode_id == episode_id)
        .order_by(StoryStudioRun.created_at.desc())
    )
    return list(result.all())


@router.post("/runs/{run_id}/cancel", response_model=StoryStudioRunResponse)
async def cancel_generation_run(
    run_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    run = await session.get(StoryStudioRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Story Studio run not found.")
    if run.status in {"queued", "running"}:
        run.status = "cancelled"
        run.current_stage = "cancelled"
        run.finished_at = datetime.now(timezone.utc)
        result = await session.scalars(
            select(ScheduledJob).where(
                ScheduledJob.task_type == "story_studio_generate",
                ScheduledJob.payload["run_id"].as_string() == str(run.id),
                ScheduledJob.is_active.is_(True),
            )
        )
        for job in result.all():
            job.is_active = False
    await session.commit()
    await session.refresh(run)
    return run


@router.post("/runs/{run_id}/approve", response_model=EpisodeResponse)
async def approve_generation_run(
    run_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    run = await session.get(StoryStudioRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Story Studio run not found.")
    if run.status != "awaiting_review" or not run.output:
        raise HTTPException(status_code=409, detail="Run is not awaiting review.")
    episode = await session.get(StoryStudioEpisode, run.episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Target episode no longer exists.")
    episode.title = run.output["title"]
    episode.synopsis = run.output["synopsis"]
    episode.story_text = run.output["story_text"]
    episode.narration_text = run.output["narration_text"]
    episode.status = "scripted"
    run.status = "succeeded"
    run.current_stage = "approved"
    run.finished_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(episode)
    return episode
