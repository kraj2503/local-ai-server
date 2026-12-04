from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.session import get_db_session
from app.schemas.career_profile import (
    CareerProfileResponse,
    CareerProfileRevisionResponse,
    CareerProfileRevisionSummary,
    CareerProfileUpdate,
)
from app.services.resume_import_service import ResumeImportError, extract_resume_text
from app.services.career_profile_service import (
    CareerProfileNotInitializedError,
    CareerProfileService,
)

router = APIRouter(
    prefix="/pwa/jobs",
    tags=["Job Assistant"],
    dependencies=[Depends(require_pwa_session)],
)


@router.get("/profile", response_model=CareerProfileResponse)
async def get_career_profile(
    session: AsyncSession = Depends(get_db_session),
):
    return await CareerProfileService(session).get_current()


@router.put("/profile", response_model=CareerProfileResponse)
async def update_career_profile(
    payload: CareerProfileUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    service = CareerProfileService(session)

    try:
        return await service.update(payload)
    except CareerProfileNotInitializedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get(
    "/profile/revisions",
    response_model=list[CareerProfileRevisionSummary],
)
async def list_career_profile_revisions(
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    return await CareerProfileService(session).list_revisions(limit=limit)


@router.get(
    "/profile/revisions/{revision_number}",
    response_model=CareerProfileRevisionResponse,
)
async def get_career_profile_revision(
    revision_number: int,
    session: AsyncSession = Depends(get_db_session),
):
    if revision_number < 1:
        raise HTTPException(status_code=422, detail="Revision number must be positive.")

    result = await CareerProfileService(session).get_revision(revision_number)
    if result is None:
        raise HTTPException(status_code=404, detail="Career profile revision not found.")
    return result

MAX_RESUME_UPLOAD_BYTES = 8 * 1024 * 1024


@router.post("/profile/resume", response_model=CareerProfileResponse)
async def upload_master_resume(
    request: Request,
    filename: str = Query(..., min_length=1, max_length=255),
    session: AsyncSession = Depends(get_db_session),
):
    """Import a PDF/TXT/Markdown resume and save its extracted text as a profile revision."""
    verify_same_origin(request)

    safe_filename = Path(filename).name.strip()
    if not safe_filename or safe_filename in {".", ".."}:
        raise HTTPException(status_code=422, detail="A valid resume filename is required.")

    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_RESUME_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Resume uploads are limited to 8 MB.")

    try:
        extracted = extract_resume_text(safe_filename, bytes(content))
    except ResumeImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    service = CareerProfileService(session)
    current = await service.get_current()
    profile_data = current.profile.model_dump(mode="python")
    profile_data["master_resume_text"] = extracted
    profile_data["master_resume_filename"] = safe_filename[:180]
    profile_data["master_resume_uploaded_at"] = datetime.now(timezone.utc)

    try:
        payload = CareerProfileUpdate(
            profile=profile_data,
            change_note=f"Imported master resume: {safe_filename[:150]}",
        )
        return await service.update(payload)
    except CareerProfileNotInitializedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
