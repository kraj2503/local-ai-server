from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.session import get_db_session
from app.db.models.resume_manager import ResumeVersion, TailoredResume
from app.schemas.resume_manager import ResumeApplicationEmailRequest
from app.services.resume_manager_service import (
    activate_resume_version,
    create_resume_batch,
    get_latest_resume_batch,
    get_resume_batch,
    list_resume_versions,
    request_resume_batch_cancel,
    resolve_private_path,
    send_resume_application_email,
    upload_resume_version,
    verify_source_version,
)

router = APIRouter(
    prefix="/pwa/jobs/resume-manager",
    tags=["Resume Manager"],
    dependencies=[Depends(require_pwa_session)],
)
MAX_UPLOAD_BYTES = 8 * 1024 * 1024


@router.get("/versions")
async def get_resume_versions(session: AsyncSession = Depends(get_db_session)):
    return {"items": await list_resume_versions(session)}


@router.post("/versions")
async def create_resume_version(
    request: Request,
    filename: str = Query(..., min_length=1, max_length=255),
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Resume uploads are limited to 8 MB.")
    version = await upload_resume_version(session, filename, bytes(content))
    return {
        "id": str(version.id),
        "version_number": version.version_number,
        "filename": version.original_filename,
        "is_active": version.is_active,
        "uploaded_profile_revision": version.uploaded_profile_revision,
    }


@router.get("/versions/{version_id}/download")
async def download_resume_source(
    version_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    version = await session.get(ResumeVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Resume version not found.")
    path = verify_source_version(version)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=Path(version.original_filename).name,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/versions/{version_id}/activate")
async def restore_resume_version(
    version_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    version = await activate_resume_version(session, version_id)
    return {
        "id": str(version.id),
        "version_number": version.version_number,
        "filename": version.original_filename,
        "is_active": version.is_active,
    }


@router.post("/runs")
async def start_resume_batch(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    run = await create_resume_batch(session)
    return {
        "id": str(run.id),
        "status": run.status,
        "total_count": run.total_count,
        "profile_revision": run.profile_revision,
        "resume_version_id": str(run.resume_version_id),
    }


@router.get("/runs/latest")
async def latest_resume_batch(session: AsyncSession = Depends(get_db_session)):
    return await get_latest_resume_batch(session)


@router.get("/runs/{run_id}")
async def resume_batch_status(run_id: uuid.UUID, session: AsyncSession = Depends(get_db_session)):
    payload = await get_resume_batch(session, run_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Resume batch not found.")
    return payload


@router.post("/runs/{run_id}/cancel")
async def cancel_resume_batch(
    run_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    return await request_resume_batch_cancel(session, run_id)


@router.get("/resumes/{resume_id}/download")
async def download_tailored_resume(
    resume_id: uuid.UUID,
    format: str = Query(default="pdf", pattern="^(pdf|tex|docx)$"),
    session: AsyncSession = Depends(get_db_session),
):
    resume = await session.get(TailoredResume, resume_id)
    if resume is None:
        raise HTTPException(status_code=404, detail="Tailored resume not found.")
    relative_path = {
        "pdf": resume.pdf_relative_path,
        "tex": resume.latex_relative_path,
        "docx": resume.docx_relative_path,
    }[format]
    if not relative_path:
        raise HTTPException(status_code=404, detail="This tailored resume has no DOCX version.")
    path = resolve_private_path(relative_path)
    if not path.is_file():
        raise HTTPException(status_code=410, detail="The private resume artifact is no longer available.")
    media_type = {
        "pdf": "application/pdf",
        "tex": "application/x-tex",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }[format]
    suffix = f".{format}"
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"HomeAI_Tailored_Resume{suffix}",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/items/{item_id}/send-email")
async def send_resume_email(
    item_id: uuid.UUID,
    payload: ResumeApplicationEmailRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    return await send_resume_application_email(session, item_id, payload)
