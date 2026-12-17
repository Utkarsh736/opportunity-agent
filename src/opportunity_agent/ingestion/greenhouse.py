from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..config import settings
from ..http.client import SafeHTTPClient
from ..http.errors import MalformedResponseError
from ..http.providers import PROVIDER_HOST_PATTERNS, greenhouse_url
from ..models import OpportunityIn


def _make_item(job: Any, board_token: str, company: str) -> OpportunityIn | None:
    if not isinstance(job, dict):
        return None
    raw_url = job.get("absolute_url")
    if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
        return None
    content = job.get("content")
    if content is not None and not isinstance(content, str):
        return None
    title = job.get("title")
    location_obj = job.get("location")
    location = (
        location_obj.get("name", "Unspecified")
        if isinstance(location_obj, dict) and isinstance(location_obj.get("name"), str)
        else "Unspecified"
    )
    try:
        return OpportunityIn(
            title=title if isinstance(title, str) and title.strip() else "Untitled",
            company=company or "Unknown",
            description=content or "",
            url=raw_url,
            source=f"greenhouse:{board_token}",
            opportunity_type="job",
            location=location,
            employment_type="Unspecified",
        )
    except (ValidationError, ValueError):
        return None


async def _fetch_with(client: SafeHTTPClient, board_token: str, company: str) -> list[OpportunityIn]:
    url = greenhouse_url(board_token)
    response = await client.get(url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise MalformedResponseError("Greenhouse response did not contain a jobs list")
    items: list[OpportunityIn] = []
    for job in payload["jobs"]:
        item = _make_item(job, board_token, company)
        if item is not None:
            items.append(item)
    return items


async def fetch_greenhouse(
    board_token: str,
    company: str,
    *,
    client: SafeHTTPClient | None = None,
) -> list[OpportunityIn]:
    """Fetch a public Greenhouse board. Use only for boards you are permitted to query."""
    if client is not None:
        return await _fetch_with(client, board_token, company)
    greenhouse_url(board_token)  # validate slug before constructing a client
    async with SafeHTTPClient(
        allowed_hosts=PROVIDER_HOST_PATTERNS["greenhouse"],
        timeout=float(settings.request_timeout_seconds),
        max_bytes=settings.max_response_bytes,
        allow_redirects=False,
        max_retries=settings.http_max_retries,
    ) as safe_client:
        return await _fetch_with(safe_client, board_token, company)
