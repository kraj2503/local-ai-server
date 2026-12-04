from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock


import pytest
from pydantic import ValidationError
@pytest.fixture
def anyio_backend():
    return "asyncio"



from app.schemas.career_profile import (
    CareerProfileData,
    CareerProfileUpdate,
)
from app.services.career_profile_service import CareerProfileService


def test_career_profile_defaults_to_empty_structured_sections():
    profile = CareerProfileData()

    assert profile.personal.full_name is None
    assert profile.skills == []
    assert profile.education == []
    assert profile.work_experience == []
    assert profile.internships == []
    assert profile.projects == []
    assert profile.preferences.salary_currency == "INR"


def test_career_profile_normalizes_repeated_skills_and_preserves_order():
    profile = CareerProfileData(skills=["Python", " python ", "FastAPI", ""])

    assert profile.skills == ["Python", "FastAPI"]


def test_career_profile_rejects_unrecognized_fields():
    with pytest.raises(ValidationError):
        CareerProfileData(unverified_achievement="should not be accepted")


def test_career_profile_rejects_negative_salary():
    with pytest.raises(ValidationError):
        CareerProfileData(preferences={"minimum_salary": -1})


def test_career_profile_serializes_dates_for_jsonb_snapshots():
    profile = CareerProfileData(
        education=[
            {
                "institution": "Example University",
                "degree": "B.Tech",
                "start_date": date(2020, 7, 1),
            }
        ]
    )

    data = profile.model_dump(mode="json")
    assert data["education"][0]["start_date"] == "2020-07-01"


class _FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _FakeSession:
    def __init__(self, profile_row):
        self.profile_row = profile_row
        self.added = []
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.refresh = AsyncMock()

    async def execute(self, _statement):
        return _FakeResult(self.profile_row)

    def add(self, item):
        self.added.append(item)


@pytest.mark.anyio
async def test_update_creates_immutable_profile_revision_snapshot():
    row = SimpleNamespace(
        id=1,
        profile_data={},
        revision=2,
        updated_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
    )
    session = _FakeSession(row)
    payload = CareerProfileUpdate(
        profile=CareerProfileData(
            personal={"full_name": "Test User"},
            skills=["Python", "FastAPI"],
        ),
        change_note="Initial verified profile",
    )

    result = await CareerProfileService(session).update(payload)

    assert result.revision == 3
    assert row.revision == 3
    assert row.profile_data["personal"]["full_name"] == "Test User"
    assert len(session.added) == 1
    revision = session.added[0]
    assert revision.revision == 3
    assert revision.snapshot == row.profile_data
    assert revision.change_note == "Initial verified profile"
    session.commit.assert_awaited_once()
    session.refresh.assert_awaited_once_with(row)
    session.rollback.assert_not_awaited()
