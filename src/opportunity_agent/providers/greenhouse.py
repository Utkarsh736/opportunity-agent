from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..http.providers import PROVIDER_HOST_PATTERNS, greenhouse_url
from .base import (
    FetchContext,
    FetchResult,
    Job,
    ListingIdentity,
    Provider,
    ProviderParseError,
    SourceEntry,
    build_source_metadata,
    clean_optional_str,
    coerce_entry,
    derive_workplace_type,
    describe_payload,
    get_provider_json,
    parse_datetime,
    posting_id_from_url,
)


def _metadata_value(metadata: Any, names: set[str]) -> str | None:
    if not isinstance(metadata, list):
        return None
    for item in metadata:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or name.strip().lower() not in names:
            continue
        value = item.get("value")
        if isinstance(value, list):
            joined = ", ".join(
                str(part).strip()
                for part in value
                if isinstance(part, (str, int, float)) and not isinstance(part, bool)
                and str(part).strip()
            )
            if joined:
                return joined
        else:
            cleaned = clean_optional_str(value)
            if cleaned:
                return cleaned
    return None


def _salary_from_job(job: Mapping[str, Any]) -> str | None:
    direct = clean_optional_str(job.get("salary"), max_len=500)
    if direct:
        return direct
    ranges = job.get("pay_input_ranges")
    if not isinstance(ranges, list) or not ranges:
        return None
    first = ranges[0]
    if not isinstance(first, dict):
        return None
    min_cents = first.get("min_cents")
    max_cents = first.get("max_cents")
    currency = clean_optional_str(first.get("currency_type") or first.get("currency")) or ""
    interval = clean_optional_str(first.get("interval")) or ""

    def _amount(cents: Any) -> str | None:
        if isinstance(cents, bool) or not isinstance(cents, (int, float)):
            return None
        value = cents / 100
        return f"{value:g}"

    low = _amount(min_cents)
    high = _amount(max_cents)
    if low and high:
        base = f"{currency} {low} - {high}".strip()
    elif low:
        base = f"{currency} {low}+".strip()
    elif high:
        base = f"{currency} up to {high}".strip()
    else:
        return None
    return f"{base} per {interval}".strip() if interval else base


def _locations_from_job(job: Mapping[str, Any]) -> tuple[list[str], str | None]:
    locations: list[str] = []
    country: str | None = None
    location_obj = job.get("location")
    if isinstance(location_obj, dict):
        name = clean_optional_str(location_obj.get("name"), max_len=300)
        if name:
            locations.append(name)
        country = clean_optional_str(location_obj.get("country"), max_len=100)
    elif isinstance(location_obj, str):
        name = clean_optional_str(location_obj, max_len=300)
        if name:
            locations.append(name)
    offices = job.get("offices")
    if isinstance(offices, list):
        for office in offices:
            if isinstance(office, dict):
                name = clean_optional_str(office.get("name"), max_len=300)
                if name and name not in locations:
                    locations.append(name)
            elif isinstance(office, str):
                name = clean_optional_str(office, max_len=300)
                if name and name not in locations:
                    locations.append(name)
    return locations, country


class GreenhouseProvider(Provider):
    id = "greenhouse"
    host_patterns = ("boards-api.greenhouse.io", "*.greenhouse.io")

    def _parse_row(
        self,
        row: Any,
        entry: SourceEntry,
        *,
        api_url: str,
        fetched_at: datetime,
    ) -> Job | None:
        if not isinstance(row, dict):
            return None
        raw_url = row.get("absolute_url")
        if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
            return None
        content = row.get("content")
        if content is not None and not isinstance(content, str):
            return None
        title = clean_optional_str(row.get("title"), max_len=1000) or "Untitled"
        locations, country = _locations_from_job(row)
        explicit_country = clean_optional_str(row.get("country"), max_len=100)
        if explicit_country:
            country = explicit_country
        metadata = row.get("metadata")
        employment_type = clean_optional_str(
            row.get("employment_type") or row.get("employmentType"), max_len=100
        ) or _metadata_value(metadata, {"employment type", "employment_type", "type"})
        workplace_type = clean_optional_str(
            row.get("workplace_type") or row.get("workplaceType"), max_len=64
        ) or derive_workplace_type(locations)
        language = clean_optional_str(
            row.get("language") or row.get("language_code") or row.get("locale"), max_len=32
        )
        posting_id = clean_optional_str(row.get("id"), max_len=200)
        if not posting_id:
            posting_id = posting_id_from_url(raw_url)
        if not posting_id:
            return None
        requisition_id = clean_optional_str(
            row.get("requisition_id") or row.get("requisitionId"), max_len=200
        )
        return Job(
            title=title,
            url=raw_url,
            company=entry.company,
            locations=locations,
            country=country,
            posted_at=parse_datetime(
                row.get("first_published") or row.get("updated_at") or row.get("created_at")
            ),
            employment_type=employment_type,
            workplace_type=workplace_type,
            salary=_salary_from_job(row),
            language=language,
            description=content or "",
            listing_identity=ListingIdentity(
                ats_provider=self.id,
                board_slug=entry.board_slug,
                posting_id=posting_id,
            ),
            requisition_id=requisition_id,
            source_metadata=build_source_metadata(
                provider=self.id,
                board_slug=entry.board_slug,
                api_url=api_url,
                fetched_at=fetched_at,
            ),
        )

    async def fetch(
        self,
        entry: SourceEntry,
        ctx: FetchContext | None = None,
    ) -> list[Job]:
        return (await self.fetch_snapshot(entry, ctx)).jobs

    async def fetch_snapshot(
        self,
        entry: SourceEntry,
        ctx: FetchContext | None = None,
    ) -> FetchResult:
        normalized = coerce_entry(entry)
        context = ctx or FetchContext()
        api_url = greenhouse_url(normalized.board_slug)
        payload = await get_provider_json(
            api_url,
            allowed_hosts=PROVIDER_HOST_PATTERNS[self.id],
            ctx=context,
        )
        if not isinstance(payload, dict):
            raise ProviderParseError(
                "Greenhouse response envelope must be an object with a 'jobs' list; "
                f"got {describe_payload(payload)}"
            )
        if "jobs" not in payload:
            raise ProviderParseError(
                "Greenhouse response envelope is missing the 'jobs' key; "
                f"got {describe_payload(payload)}"
            )
        rows = payload["jobs"]
        if not isinstance(rows, list):
            raise ProviderParseError(
                f"Greenhouse response 'jobs' must be a list; got {describe_payload(rows)}"
            )
        fetched_at = context.fetched_at or datetime.now(UTC)
        jobs: list[Job] = []
        for row in rows:
            try:
                job = self._parse_row(row, normalized, api_url=api_url, fetched_at=fetched_at)
            except Exception:  # noqa: BLE001 - never let one malformed row crash the source
                job = None
            if job is not None:
                jobs.append(job)
        rejected = len(rows) - len(jobs)
        return FetchResult(
            jobs=jobs,
            complete=rejected == 0,
            rejected_rows=rejected,
            rows_seen=len(rows),
        )
