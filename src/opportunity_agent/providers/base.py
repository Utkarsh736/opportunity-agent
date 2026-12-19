"""Provider contract and normalized Job model."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..config import settings
from ..http.client import SafeHTTPClient
from ..http.errors import MalformedResponseError
from ..http.providers import ProviderInputError
from ..http.ssrf import host_matches_patterns
from ..models import ListingIdentity, OpportunityIn


def utcnow() -> datetime:
    return datetime.now(UTC)


class UnknownProviderError(ProviderInputError):
    code = "unknown_provider"


class ProviderParseError(MalformedResponseError):
    code = "provider_parse_error"


class Job(BaseModel):
    """Normalized provider posting, independent of ATS envelope details."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=1000)
    url: str = Field(max_length=2000)
    company: str = Field(default="Unknown", max_length=300)
    locations: list[str] = Field(default_factory=list, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    posted_at: datetime | None = None
    employment_type: str | None = Field(default=None, max_length=100)
    workplace_type: str | None = Field(default=None, max_length=64)
    salary: str | None = Field(default=None, max_length=500)
    language: str | None = Field(default=None, max_length=32)
    description: str = ""
    listing_identity: ListingIdentity
    requisition_id: str | None = Field(default=None, max_length=200)
    source_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or any(ord(ch) < 0x20 or ch.isspace() for ch in value)
        ):
            raise ValueError("Job URL must be an HTTPS URL without whitespace/control characters")
        return value

    @field_validator("locations")
    @classmethod
    def _validate_locations(cls, value: list[str]) -> list[str]:
        return clean_string_list(value, max_items=100, max_len=300)

    def to_opportunity(self) -> OpportunityIn:
        """Adapt a normalized Job into the existing persisted opportunity model."""
        source = str(
            self.source_metadata.get("source")
            or f"{self.listing_identity.ats_provider}:{self.listing_identity.board_slug}"
        )
        return OpportunityIn(
            title=self.title,
            company=self.company,
            description=self.description,
            url=self.url,
            source=source,
            opportunity_type="job",
            location="; ".join(self.locations) if self.locations else "Unspecified",
            employment_type=self.employment_type or "Unspecified",
            posted_at=self.posted_at,
            locations=list(self.locations),
            country=self.country,
            workplace_type=self.workplace_type,
            salary=self.salary,
            language=self.language,
            listing_identity=self.listing_identity,
            requisition_id=self.requisition_id,
            source_metadata=dict(self.source_metadata),
        )


class SourceEntry(BaseModel):
    """Input describing a provider board/source to fetch."""

    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=64)
    company: str = Field(default="Unknown", max_length=300)
    board_slug: str = Field(default="", max_length=128)
    url: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        values = dict(data)
        for alias in ("board_or_slug", "slug", "token"):
            if alias in values and "board_slug" not in values:
                values["board_slug"] = values.pop(alias)
        if values.get("company") is None:
            values["company"] = "Unknown"
        if isinstance(values.get("company"), str):
            values["company"] = values["company"].strip() or "Unknown"
        if isinstance(values.get("provider"), str):
            values["provider"] = values["provider"].strip().lower() or None
        return values

    @property
    def board_or_slug(self) -> str:
        return self.board_slug


# Friendly aliases for callers that prefer the longer names.
ProviderEntry = SourceEntry


@dataclass(frozen=True)
class FetchContext:
    client: SafeHTTPClient | None = None
    fetched_at: datetime | None = None
    timeout_seconds: float | None = None
    max_response_bytes: int | None = None
    max_retries: int | None = None


ProviderContext = FetchContext


@dataclass(frozen=True)
class FetchResult:
    """Outcome of fetching one source board.

    ``complete`` means the snapshot is a faithful picture of the whole board:
    every row the provider returned was parsed. When any row was rejected the
    snapshot is *inconclusive* — callers must not treat absent listings as
    closed based on it.
    """

    jobs: list[Job]
    complete: bool = True
    rejected_rows: int = 0
    rows_seen: int = 0


def coerce_entry(entry: SourceEntry | Mapping[str, Any]) -> SourceEntry:
    if isinstance(entry, SourceEntry):
        return entry
    return SourceEntry.model_validate(entry)


def clean_optional_str(value: Any, *, max_len: int | None = None) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if max_len is not None:
        cleaned = cleaned[:max_len]
    return cleaned


def clean_string_list(value: Any, *, max_items: int = 100, max_len: int = 300) -> list[str]:
    if not isinstance(value, list):
        return []
    results: list[str] = []
    for item in value:
        cleaned = clean_optional_str(item, max_len=max_len)
        if cleaned and cleaned not in results:
            results.append(cleaned)
        if len(results) >= max_items:
            break
    return results


def parse_datetime(value: Any) -> datetime | None:
    """Defensively parse ISO strings, epoch seconds, or epoch milliseconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp <= 0:
            return None
        if timestamp > 100_000_000_000:  # milliseconds
            timestamp /= 1000.0
        try:
            return datetime.fromtimestamp(timestamp, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if re.fullmatch(r"\d+(?:\.\d+)?", raw):
            return parse_datetime(float(raw))
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def posting_id_from_url(url: str) -> str | None:
    try:
        parts = [part for part in urlsplit(url).path.split("/") if part]
    except ValueError:
        return None
    if not parts:
        return None
    candidate = parts[-1]
    if candidate.lower() in {"apply", "job"} and len(parts) > 1:
        candidate = parts[-2]
    return candidate if candidate else None


def derive_workplace_type(locations: Sequence[str]) -> str | None:
    joined = " ".join(locations).lower()
    if "hybrid" in joined:
        return "hybrid"
    if "remote" in joined:
        return "remote"
    if "on-site" in joined or "onsite" in joined or "in-office" in joined:
        return "onsite"
    return None


def describe_payload(value: Any) -> str:
    """Short, safe description of an unexpected envelope for error messages."""
    if isinstance(value, dict):
        keys = sorted(str(key) for key in value)
        shown = keys[:10]
        extra = f", +{len(keys) - len(shown)} more" if len(keys) > len(shown) else ""
        return f"object(keys={shown}{extra})"
    if isinstance(value, list):
        return f"list(len={len(value)})"
    if isinstance(value, str):
        return f"str(len={len(value)})"
    return type(value).__name__


def build_source_metadata(
    *,
    provider: str,
    board_slug: str,
    api_url: str,
    fetched_at: datetime,
) -> dict[str, Any]:
    return {
        "provider": provider,
        "board_slug": board_slug,
        "source": f"{provider}:{board_slug}",
        "api_url": api_url,
        "fetched_at": fetched_at.isoformat(),
    }


async def get_provider_json(
    url: str,
    *,
    allowed_hosts: Sequence[str],
    ctx: FetchContext,
) -> Any:
    """Fetch JSON via an injected test client or the SSRF-safe client."""
    if ctx.client is not None:
        response = await ctx.client.get(url)
        response.raise_for_status()
        return response.json()
    timeout = float(
        ctx.timeout_seconds
        if ctx.timeout_seconds is not None
        else settings.request_timeout_seconds
    )
    max_bytes = (
        ctx.max_response_bytes
        if ctx.max_response_bytes is not None
        else settings.max_response_bytes
    )
    max_retries = ctx.max_retries if ctx.max_retries is not None else settings.http_max_retries
    async with SafeHTTPClient(
        allowed_hosts=allowed_hosts,
        timeout=timeout,
        max_bytes=max_bytes,
        allow_redirects=False,
        max_retries=max_retries,
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()


class Provider(ABC):
    """Contract implemented by every ATS/source provider."""

    id: ClassVar[str]
    host_patterns: ClassVar[tuple[str, ...]] = ()

    def detect(self, entry: SourceEntry | Mapping[str, Any]) -> bool:
        """Optional provider detection from explicit id or a source URL."""
        try:
            normalized = coerce_entry(entry)
        except Exception:  # noqa: BLE001 - malformed entries simply do not match
            return False
        if normalized.provider:
            return normalized.provider.lower() == self.id.lower()
        if normalized.url and self.host_patterns:
            try:
                host = (urlsplit(normalized.url).hostname or "").lower()
            except ValueError:
                return False
            if host and host_matches_patterns(host, self.host_patterns):
                return True
        return False

    @abstractmethod
    async def fetch(
        self,
        entry: SourceEntry,
        ctx: FetchContext | None = None,
    ) -> list[Job]:
        """Fetch and normalize jobs from a source, filtering malformed rows."""

    async def fetch_snapshot(
        self,
        entry: SourceEntry,
        ctx: FetchContext | None = None,
    ) -> FetchResult:
        """Fetch with snapshot accounting. Providers that skip malformed rows
        should override this to report ``complete=False`` and the rejected
        count; the default assumes ``fetch`` already accounted for every row.
        """
        jobs = await self.fetch(entry, ctx)
        return FetchResult(jobs=jobs, complete=True, rejected_rows=0, rows_seen=len(jobs))
