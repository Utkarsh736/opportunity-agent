from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, HttpUrl


def utcnow() -> datetime:
    return datetime.now(UTC)


class ResumeProfile(BaseModel):
    headline: str = "Applied AI/ML Engineer"
    skills: list[str] = Field(default_factory=list)
    experience: str = ""
    preferred_roles: list[str] = Field(default_factory=lambda: ["AI/ML Engineer", "Data Scientist"])
    preferred_work_types: list[str] = Field(default_factory=lambda: ["full-time", "contract", "freelance"])
    location_preferences: list[str] = Field(default_factory=lambda: ["India", "Remote"])
    minimum_match_score: float = 0.25


class OpportunityIn(BaseModel):
    title: str
    company: str = "Unknown"
    description: str = ""
    url: HttpUrl | str
    source: str = "manual"
    opportunity_type: str = "job"  # job or freelance
    location: str = "Unspecified"
    employment_type: str = "Unspecified"
    posted_at: datetime | None = None
    skills: list[str] = Field(default_factory=list)
    raw_description: str = ""
    integrity_findings: list[dict[str, Any]] = Field(default_factory=list)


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
