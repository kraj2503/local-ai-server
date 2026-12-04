from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.career_profile import CareerProfile, CareerProfileRevision
from app.schemas.career_profile import (
    CareerProfileData,
    CareerProfileResponse,
    CareerProfileRevisionResponse,
    CareerProfileRevisionSummary,
    CareerProfileUpdate,
)


PROFILE_ID = 1


class CareerProfileNotInitializedError(RuntimeError):
    """Raised when the career-profile migration has not seeded the singleton row."""


class CareerProfileService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_current(self) -> CareerProfileResponse:
        record = await self.session.get(CareerProfile, PROFILE_ID)
        if record is None:
            return CareerProfileResponse(
                revision=0,
                profile=CareerProfileData(),
                updated_at=None,
            )

        return CareerProfileResponse(
            revision=record.revision,
            profile=CareerProfileData.model_validate(record.profile_data),
            updated_at=record.updated_at,
        )

    async def update(self, payload: CareerProfileUpdate) -> CareerProfileResponse:
        try:
            result = await self.session.execute(
                select(CareerProfile)
                .where(CareerProfile.id == PROFILE_ID)
                .with_for_update()
            )
            record = result.scalar_one_or_none()

            if record is None:
                raise CareerProfileNotInitializedError(
                    "Career profile storage is not initialized. Apply the job-assistant migration first."
                )

            next_revision = record.revision + 1
            snapshot = payload.profile.model_dump(mode="json")

            revision = CareerProfileRevision(
                profile_id=PROFILE_ID,
                revision=next_revision,
                snapshot=snapshot,
                change_note=payload.change_note,
            )

            record.profile_data = snapshot
            record.revision = next_revision
            self.session.add(revision)

            await self.session.commit()
            await self.session.refresh(record)

            return CareerProfileResponse(
                revision=record.revision,
                profile=CareerProfileData.model_validate(record.profile_data),
                updated_at=record.updated_at,
            )
        except Exception:
            await self.session.rollback()
            raise

    async def list_revisions(self, limit: int = 50) -> list[CareerProfileRevisionSummary]:
        result = await self.session.execute(
            select(CareerProfileRevision)
            .where(CareerProfileRevision.profile_id == PROFILE_ID)
            .order_by(CareerProfileRevision.revision.desc())
            .limit(limit)
        )
        records = result.scalars().all()
        return [
            CareerProfileRevisionSummary(
                revision=item.revision,
                change_note=item.change_note,
                created_at=item.created_at,
            )
            for item in records
        ]

    async def get_revision(self, revision_number: int) -> CareerProfileRevisionResponse | None:
        result = await self.session.execute(
            select(CareerProfileRevision).where(
                CareerProfileRevision.profile_id == PROFILE_ID,
                CareerProfileRevision.revision == revision_number,
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            return None

        return CareerProfileRevisionResponse(
            revision=record.revision,
            change_note=record.change_note,
            created_at=record.created_at,
            profile=CareerProfileData.model_validate(record.snapshot),
        )
