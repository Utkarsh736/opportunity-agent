from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..config import settings
from ..http.client import SafeHTTPClient
from ..http.errors import MalformedResponseError
from ..http.providers import PROVIDER_HOST_PATTERNS, lever_url
from ..models import OpportunityIn


def _make_item(job: Any, company_slug: str, company: str) -> OpportunityIn | None:
    if not isinstance(job, dict):
        return None
    raw_url = job.get("hostedUrl")
    if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
        return None
    description = job.get("descriptionPlain")
    if description is None:
        description = ""
    if not isinstance(description, str):
        return None
    title = job.get("text")
    categories = job.get("categories")
    location = "Unspecified"
    employment_type = "Unspecified"
    if isinstance(categories, dict):
        if isinstance(categories.get("location"), str):
            location = categories["location"]
        if isinstance(categories.get("commitment"), str):
            employment_type = categories["commitment"]
    try:
        return OpportunityIn(
            title=title if isinstance(title, str) and title.strip() else "Untitled",
            company=company or "Unknown",
            description=description,
            url=raw_url,
            source=f"lever:{company_slug}",
            opportunity_type="job",
            location=location,
            employment_type=employment_type,
        )
    except (ValidationError, ValueError):
        return None


async def _fetch_with(client: SafeHTTPClient, company_slug: str, company: str) -> list[OpportunityIn]:
    url = lever_url(company_slug)
    response = await client.get(url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise MalformedResponseError("Lever response was not a list")
    items: list[OpportunityIn] = []
    for job in payload:
        item = _make_item(job, company_slug, company)
        if item is not None:
            items.append(item)
    return items


async def fetch_lever(
    company_slug: str,
    company: str,
    *,
    client: SafeHTTPClient | None = None,
) -> list[OpportunityIn]:
    """Fetch public Lever postings for a company slug."""
    if client is not None:
        return await _fetch_with(client, company_slug, company)
    lever_url(company_slug)  # validate slug before constructing a client
    async with SafeHTTPClient(
        allowed_hosts=PROVIDER_HOST_PATTERNS["lever"],
        timeout=float(settings.request_timeout_seconds),
        max_bytes=settings.max_response_bytes,
        allow_redirects=False,
        max_retries=settings.http_max_retries,
    ) as safe_client:
        return await _fetch_with(safe_client, company_slug, company)
