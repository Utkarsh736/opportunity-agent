from __future__ import annotations

from ..http.client import SafeHTTPClient
from ..models import OpportunityIn
from ..providers import FetchContext, GreenhouseProvider, SourceEntry

_provider = GreenhouseProvider()


async def fetch_greenhouse(
    board_token: str,
    company: str,
    *,
    client: SafeHTTPClient | None = None,
) -> list[OpportunityIn]:
    """Fetch a public Greenhouse board. Use only for boards you are permitted to query."""
    entry = SourceEntry(provider="greenhouse", company=company, board_slug=board_token)
    jobs = await _provider.fetch(entry, FetchContext(client=client))
    return [job.to_opportunity() for job in jobs]
