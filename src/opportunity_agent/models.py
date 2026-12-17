from datetime import UTC, datetime
from typing import Any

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


class OpportunityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=1000)
    company: str = Field(default="Unknown", max_length=300)
    description: str = Field(default="", max_length=200_000)
    url: HttpUrl | str
    source: str = Field(default="manual", max_length=200)
    opportunity_type: str = Field(default="job", max_length=50)
    location: str = Field(default="Unspecified", max_length=300)
    employment_type: str = Field(default="Unspecified", max_length=100)
    posted_at: datetime | None = None
    skills: list[str] = Field(default_factory=list, max_length=100)
    raw_description: str = Field(default="", max_length=200_000)
    integrity_findings: list[dict[str, Any]] = Field(default_factory=list, max_length=200)

    @field_validator("skills")
    @classmethod
    def _validate_skills(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value)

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


class MatchResult(BaseModel):
    opportunity_id: int
    score: float
    matched_skills: list[str]
    missing_skills: list[str]
    rationale: str
    risks: list[str] = Field(default_factory=list)
    recommended_action: str


class RankedOpportunity(BaseModel):
    opportunity: Opportunity
    match: MatchResult
