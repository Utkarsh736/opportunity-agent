from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


def _validate_string_list(value: list[str], *, max_items: int = 100, max_len: int = 200) -> list[str]:
    if len(value) > max_items:
        raise ValueError(f"At most {max_items} entries are allowed")
    for entry in value:
        if not isinstance(entry, str) or len(entry) > max_len:
            raise ValueError(f"Entries must be strings of at most {max_len} characters")
    return value


class ResumeProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    headline: str = Field(default="Applied AI/ML Engineer", min_length=1, max_length=200)
    skills: list[str] = Field(default_factory=list, max_length=100)
    experience: str = Field(default="", max_length=10_000)
    preferred_roles: list[str] = Field(
        default_factory=lambda: ["AI/ML Engineer", "Data Scientist"]
    )
    preferred_work_types: list[str] = Field(
        default_factory=lambda: ["full-time", "contract", "freelance"]
    )
    location_preferences: list[str] = Field(default_factory=lambda: ["India", "Remote"])
    minimum_match_score: float = Field(default=0.25, ge=0.0, le=1.0)

    @field_validator("skills", "preferred_roles", "preferred_work_types", "location_preferences")
    @classmethod
    def _validate_lists(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value)


class ListingIdentity(BaseModel):
    """Stable identity of a posting within an ATS board."""

    model_config = ConfigDict(extra="forbid")

    ats_provider: str = Field(min_length=1, max_length=64)
    board_slug: str = Field(min_length=1, max_length=64)
    posting_id: str = Field(min_length=1, max_length=200)


class OpportunityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=1000)
    company: str = Field(default="Unknown", max_length=300)
    description: str = Field(default="")
    url: HttpUrl | str
    source: str = Field(default="manual", max_length=200)
    opportunity_type: str = Field(default="job", max_length=50)
    location: str = Field(default="Unspecified", max_length=300)
    locations: list[str] = Field(default_factory=list, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    employment_type: str = Field(default="Unspecified", max_length=100)
    workplace_type: str | None = Field(default=None, max_length=64)
    salary: str | None = Field(default=None, max_length=500)
    language: str | None = Field(default=None, max_length=32)
    posted_at: datetime | None = None
    skills: list[str] = Field(default_factory=list, max_length=100)
    listing_identity: ListingIdentity | None = None
    requisition_id: str | None = Field(default=None, max_length=200)
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    raw_description: str = Field(default="")
    integrity_findings: list[dict[str, Any]] = Field(default_factory=list, max_length=200)

    @field_validator("skills")
    @classmethod
    def _validate_skills(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value)

    @field_validator("locations")
    @classmethod
    def _validate_locations(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value, max_len=300)

    @field_validator("url")
    @classmethod
    def _validate_url_length(cls, value: HttpUrl | str) -> HttpUrl | str:
        text = str(value)
        if len(text) > 2000:
            raise ValueError("URL is too long")
        if any(ord(ch) < 0x20 or ch.isspace() for ch in text):
            raise ValueError("URL must not contain whitespace or control characters")
        return value


class Opportunity(OpportunityIn):
    id: int
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime | None = None
    last_seen_at: datetime | None = None
    closed_at: datetime | None = None
    status: str = Field(default="active", max_length=32)
    # User triage mark: "shortlisted", "dismissed", or None (unmarked).
    user_state: str | None = Field(default=None, max_length=32)


class MatchResult(BaseModel):
    opportunity_id: int
    score: float
    matched_skills: list[str]
    missing_skills: list[str]
    rationale: str
    risks: list[str] = Field(default_factory=list)
    recommended_action: str
    preference_scores: dict[str, float] = Field(default_factory=dict)


class RankedOpportunity(BaseModel):
    opportunity: Opportunity
    match: MatchResult


ApplicationStatus = Literal[
    "saved", "applied", "screening", "interview", "offer", "rejected", "withdrawn"
]


class ApplicationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: int = Field(ge=1)
    status: ApplicationStatus = "saved"
    notes: str = Field(default="", max_length=5000)


class ApplicationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ApplicationStatus | None = None
    notes: str | None = Field(default=None, max_length=5000)


class Application(BaseModel):
    id: int
    opportunity_id: int
    status: str
    notes: str = ""
    applied_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime | None = None


class OpportunityMarkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Explicit null clears the mark.
    state: Literal["shortlisted", "dismissed"] | None = None


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: int = Field(ge=1)
    # Omit to draft from the stored search profile.
    profile: ResumeProfile | None = None


class DraftResult(BaseModel):
    opportunity_id: int
    subject: str
    draft: str
    source: Literal["llm", "template"]
    # Set when the generated draft was saved (see /applications/drafts).
    id: int | None = None


class ApplicationDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: int = Field(ge=1)
    subject: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=20_000)
    source: Literal["llm", "template", "manual"] = "manual"


class ApplicationDraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=20_000)


class ApplicationDraft(BaseModel):
    id: int
    opportunity_id: int
    subject: str = ""
    body: str = ""
    source: str = "manual"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime | None = None
