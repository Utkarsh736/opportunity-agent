from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..http.providers import PROVIDER_HOST_PATTERNS, lever_url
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


def _salary_from_job(job: Mapping[str, Any]) -> str | None:
    direct = clean_optional_str(job.get("salary"), max_len=500)
    if direct:
        return direct
    salary_range = job.get("salaryRange")
    if not isinstance(salary_range, dict):
        return None
    currency = clean_optional_str(salary_range.get("currency")) or ""
    interval = clean_optional_str(salary_range.get("interval")) or ""

    def _amount(value: Any) -> str | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return f"{value:g}"

    low = _amount(salary_range.get("min"))
    high = _amount(salary_range.get("max"))
    if low and high:
        base = f"{currency} {low} - {high}".strip()
    elif low:
        base = f"{currency} {low}+".strip()
    elif high:
        base = f"{currency} up to {high}".strip()
    else:
        return None
    return f"{base} per {interval}".strip() if interval else base


def _locations_from_categories(categories: Any) -> tuple[list[str], str | None]:
    if not isinstance(categories, dict):
        return [], None
    locations: list[str] = []

    def _add(value: Any) -> None:
        name = clean_optional_str(value, max_len=300)
        if name and name not in locations:
            locations.append(name)

    all_locations = categories.get("allLocations")
    if isinstance(all_locations, list):
        for item in all_locations:
            if isinstance(item, dict):
                _add(item.get("name"))
            else:
                _add(item)
    _add(categories.get("location"))
    country = clean_optional_str(categories.get("country"), max_len=100)
    return locations, country


class LeverProvider(Provider):
    id = "lever"
    host_patterns = ("api.lever.co", "*.lever.co")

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
        raw_url = row.get("hostedUrl")
        if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
            return None
        description = row.get("descriptionPlain")
        if description is None:
            description = row.get("description")
        if description is None:
            description = ""
        if not isinstance(description, str):
            return None
        title = clean_optional_str(row.get("text"), max_len=1000) or "Untitled"
        categories = row.get("categories")
        locations, country = _locations_from_categories(categories)
        explicit_country = clean_optional_str(row.get("country"), max_len=100)
        if explicit_country:
            country = explicit_country
        category_dict = categories if isinstance(categories, dict) else {}
        employment_type = clean_optional_str(category_dict.get("commitment"), max_len=100)
        workplace_type = clean_optional_str(
            row.get("workplaceType") or row.get("workplace_type"), max_len=64
        ) or derive_workplace_type(locations)
        language = clean_optional_str(
            row.get("language")
            or row.get("languageCode")
            or category_dict.get("language"),
            max_len=32,
        )
        posting_id = clean_optional_str(row.get("id"), max_len=200)
        if not posting_id:
            posting_id = posting_id_from_url(raw_url)
        if not posting_id:
            return None
        requisition_id = clean_optional_str(
            row.get("requisitionId")
            or row.get("requisition_id")
            or category_dict.get("requisitionId")
            or category_dict.get("requisition_id"),
            max_len=200,
        )
        return Job(
            title=title,
            url=raw_url,
            company=entry.company,
            locations=locations,
            country=country,
            posted_at=parse_datetime(row.get("createdAt") or row.get("created_at")),
            employment_type=employment_type,
            workplace_type=workplace_type,
            salary=_salary_from_job(row),
            language=language,
            description=description,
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
        api_url = lever_url(normalized.board_slug)
        payload = await get_provider_json(
            api_url,
            allowed_hosts=PROVIDER_HOST_PATTERNS[self.id],
            ctx=context,
        )
        if not isinstance(payload, list):
            raise ProviderParseError(
                "Lever response envelope must be a list of postings; "
                f"got {describe_payload(payload)}"
            )
        fetched_at = context.fetched_at or datetime.now(UTC)
        jobs: list[Job] = []
        for row in payload:
            try:
                job = self._parse_row(row, normalized, api_url=api_url, fetched_at=fetched_at)
            except Exception:  # noqa: BLE001 - never let one malformed row crash the source
                job = None
            if job is not None:
                jobs.append(job)
        rejected = len(payload) - len(jobs)
        return FetchResult(
            jobs=jobs,
            complete=rejected == 0,
            rejected_rows=rejected,
            rows_seen=len(payload),
        )
