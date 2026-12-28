from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ShortText = Annotated[str, Field(min_length=1, max_length=500)]
LongText = Annotated[str, Field(max_length=10_000)]


def _clean_optional_text(value: str | None) -> str | None:
    if value is None or not isinstance(value, str):
        return value
    cleaned = value.strip()
    return cleaned or None


def _clean_string_list(values: list[str] | None) -> list[str]:
    if values is None:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            return values
        item = value.strip()
        if not item:
            continue
        key = item.casefold()
        if key not in seen:
            cleaned.append(item)
            seen.add(key)
    return cleaned


class ProfileSection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PersonalDetails(ProfileSection):
    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    current_location: str | None = Field(default=None, max_length=200)
    linkedin_url: str | None = Field(default=None, max_length=2_000)
    github_url: str | None = Field(default=None, max_length=2_000)
    portfolio_url: str | None = Field(default=None, max_length=2_000)

    @field_validator(
        "full_name",
        "email",
        "phone",
        "current_location",
        "linkedin_url",
        "github_url",
        "portfolio_url",
        mode="before",
    )
    @classmethod
    def clean_text(cls, value):
        return _clean_optional_text(value)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str | None) -> str | None:
        if value is not None and ("@" not in value or any(ch.isspace() for ch in value)):
            raise ValueError("email must be a valid email address")
        return value


class EducationEntry(ProfileSection):
    institution: ShortText
    degree: str | None = Field(default=None, max_length=200)
    field_of_study: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    grade: str | None = Field(default=None, max_length=100)
    description: LongText | None = None

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("education end_date cannot be before start_date")
        return self


class ExperienceEntry(ProfileSection):
    company: ShortText
    title: ShortText
    location: str | None = Field(default=None, max_length=200)
    employment_type: str | None = Field(default=None, max_length=100)
    start_date: date | None = None
    end_date: date | None = None
    is_current: bool = False
    summary: LongText | None = None
    achievements: list[LongText] = Field(default_factory=list, max_length=100)
    technologies: list[ShortText] = Field(default_factory=list, max_length=100)

    @field_validator("achievements", "technologies", mode="before")
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_string_list(values)

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("experience end_date cannot be before start_date")
        if self.is_current and self.end_date is not None:
            raise ValueError("current experience must not have an end_date")
        return self


class ProjectEntry(ProfileSection):
    name: ShortText
    role: str | None = Field(default=None, max_length=200)
    description: LongText | None = None
    technologies: list[ShortText] = Field(default_factory=list, max_length=100)
    outcomes: list[LongText] = Field(default_factory=list, max_length=100)
    url: str | None = Field(default=None, max_length=2_000)

    @field_validator("technologies", "outcomes", mode="before")
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_string_list(values)


class CertificationEntry(ProfileSection):
    name: ShortText
    issuer: str | None = Field(default=None, max_length=200)
    issue_date: date | None = None
    expiry_date: date | None = None
    credential_id: str | None = Field(default=None, max_length=200)
    credential_url: str | None = Field(default=None, max_length=2_000)


class JobPreferences(ProfileSection):
    preferred_titles: list[ShortText] = Field(default_factory=list, max_length=100)
    industries: list[ShortText] = Field(default_factory=list, max_length=100)
    preferred_locations: list[ShortText] = Field(default_factory=list, max_length=100)
    work_arrangements: list[ShortText] = Field(default_factory=list, max_length=10)
    minimum_salary: int | None = Field(default=None, ge=0, le=2_000_000_000)
    target_salary: int | None = Field(default=None, ge=0, le=2_000_000_000)
    salary_currency: str = Field(default="INR", min_length=3, max_length=3)
    experience_level: str | None = Field(default=None, max_length=100)
    excluded_companies: list[ShortText] = Field(default_factory=list, max_length=200)

    @field_validator(
        "preferred_titles",
        "industries",
        "preferred_locations",
        "work_arrangements",
        "excluded_companies",
        mode="before",
    )
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_string_list(values)

    @field_validator("salary_currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_salary_range(self):
        if (
            self.minimum_salary is not None
            and self.target_salary is not None
            and self.target_salary < self.minimum_salary
        ):
            raise ValueError("target_salary cannot be lower than minimum_salary")
        return self


class TextVariant(ProfileSection):
    """A user-approved, verbatim alternative; resumes pick the best match for a job."""

    label: str = Field(default="", max_length=100)
    text: Annotated[str, Field(min_length=1, max_length=10_000)]


class SkillGroup(ProfileSection):
    """A labelled skill line exactly as the candidate groups it, e.g. "Backend: FastAPI, Kafka"."""

    label: str = Field(min_length=1, max_length=100)
    items: list[ShortText] = Field(default_factory=list, max_length=100)

    @field_validator("items", mode="before")
    @classmethod
    def clean_items(cls, values: list[str]) -> list[str]:
        return _clean_string_list(values)


class CareerProfileData(ProfileSection):
    personal: PersonalDetails = Field(default_factory=PersonalDetails)
    professional_headline: str | None = Field(default=None, max_length=300)
    professional_summary: str | None = Field(default=None, max_length=10_000)
    summary_variants: list[TextVariant] = Field(default_factory=list, max_length=10)
    headline_variants: list[TextVariant] = Field(default_factory=list, max_length=10)
    skill_groups: list[SkillGroup] = Field(default_factory=list, max_length=20)
    skills: list[ShortText] = Field(default_factory=list, max_length=300)
    languages: list[ShortText] = Field(default_factory=list, max_length=100)
    education: list[EducationEntry] = Field(default_factory=list, max_length=100)
    work_experience: list[ExperienceEntry] = Field(default_factory=list, max_length=100)
    internships: list[ExperienceEntry] = Field(default_factory=list, max_length=100)
    projects: list[ProjectEntry] = Field(default_factory=list, max_length=200)
    certifications: list[CertificationEntry] = Field(default_factory=list, max_length=200)
    preferences: JobPreferences = Field(default_factory=JobPreferences)
    # This is extracted, user-verified source text; original file storage is a later slice.
    master_resume_text: str | None = Field(default=None, max_length=100_000)
    master_resume_filename: str | None = Field(default=None, max_length=180)
    master_resume_uploaded_at: datetime | None = None

    @field_validator("skills", "languages", mode="before")
    @classmethod
    def clean_string_lists(cls, values: list[str]) -> list[str]:
        return _clean_string_list(values)

    @field_validator(
        "professional_headline", "professional_summary", "master_resume_text",
        "master_resume_filename", mode="before"
    )
    @classmethod
    def clean_long_text(cls, value):
        return _clean_optional_text(value)


class CareerProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: CareerProfileData
    change_note: str | None = Field(default=None, max_length=500)

    @field_validator("change_note", mode="before")
    @classmethod
    def clean_change_note(cls, value):
        return _clean_optional_text(value)


class CareerProfileResponse(BaseModel):
    revision: int
    profile: CareerProfileData
    updated_at: datetime | None = None


class CareerProfileRevisionSummary(BaseModel):
    revision: int
    change_note: str | None = None
    created_at: datetime


class CareerProfileRevisionResponse(CareerProfileRevisionSummary):
    profile: CareerProfileData
