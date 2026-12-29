from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.cutout_tales import options, pipeline

router = APIRouter(
    prefix="/pwa/cutout-tales",
    tags=["Cutout Tales"],
    dependencies=[Depends(require_pwa_session)],
)

_NO_STORE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


class JobCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    script: str = Field(default="", max_length=20000)
    template: Literal["vault"] | None = None
    speed: float = Field(default=1.0, ge=0.7, le=1.4)
    use_llm: bool = True
    music: Literal["none", "calm", "suspense"] = "calm"
    orientation: Literal["vertical", "landscape"] = "vertical"
    ending: Literal["none", "continued", "end"] = "none"


class ScriptCheck(BaseModel):
    script: str = Field(max_length=40000)


def _job_or_404(settings: Settings, job_id: str) -> dict:
    try:
        return pipeline.read_job(settings, job_id)
    except pipeline.CutoutError as exc:
        raise HTTPException(status_code=404, detail="Cutout Tales job not found.") from exc


@router.get("/status")
async def status(settings: Settings = Depends(get_settings)):
    return pipeline.readiness(settings)


@router.get("/options")
async def story_options(settings: Settings = Depends(get_settings)):
    return options.story_options(settings.cutout_tales_max_script_chars)


@router.post("/check")
async def check_script(payload: ScriptCheck, request: Request, settings: Settings = Depends(get_settings)):
    verify_same_origin(request)
    return options.check_script(payload.script, settings.cutout_tales_max_script_chars)


@router.get("/jobs")
async def list_jobs(settings: Settings = Depends(get_settings)):
    return pipeline.list_jobs(settings)


@router.post("/jobs", status_code=202)
async def create_job(
    payload: JobCreate,
    background_tasks: BackgroundTasks,
    request: Request,
    settings: Settings = Depends(get_settings),
):
    verify_same_origin(request)
    if payload.template is None and len(payload.script.strip()) < 20:
        raise HTTPException(status_code=422, detail="Write a script of at least 20 characters, or pick a premade video.")
    state = pipeline.readiness(settings)
    if not state["ready"]:
        raise HTTPException(status_code=503, detail=" ".join(state["problems"]))
    try:
        job = pipeline.create_job(
            settings, payload.title, payload.script,
            speed=payload.speed, use_llm=payload.use_llm, music=payload.music, orientation=payload.orientation, template=payload.template, ending=payload.ending,
        )
    except pipeline.CutoutError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background_tasks.add_task(pipeline.run_job, settings, job["id"])
    return job


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, settings: Settings = Depends(get_settings)):
    return _job_or_404(settings, job_id)


@router.get("/jobs/{job_id}/video")
async def job_video(job_id: str, settings: Settings = Depends(get_settings)):
    job = _job_or_404(settings, job_id)
    path = pipeline.artefact(settings, job_id, "final.mp4")
    if path is None:
        raise HTTPException(status_code=404, detail="The video is not ready.")
    safe = "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in job["title"]).strip().replace(" ", "-") or "cutout-tale"
    return FileResponse(path, media_type="video/mp4", filename=f"{safe}.mp4", headers=_NO_STORE)


@router.get("/jobs/{job_id}/preview")
async def job_preview(job_id: str, settings: Settings = Depends(get_settings)):
    _job_or_404(settings, job_id)
    path = pipeline.artefact(settings, job_id, "qc1.jpg")
    if path is None:
        raise HTTPException(status_code=404, detail="The preview is not ready.")
    return FileResponse(path, media_type="image/jpeg", headers=_NO_STORE)


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(job_id: str, request: Request, settings: Settings = Depends(get_settings)):
    verify_same_origin(request)
    _job_or_404(settings, job_id)
    try:
        pipeline.delete_job(settings, job_id)
    except pipeline.CutoutError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
