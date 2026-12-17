from __future__ import annotations

from ..http.client import SafeHTTPClient
from ..models import OpportunityIn
from ..providers import FetchContext, LeverProvider, SourceEntry

_provider = LeverProvider()


async def fetch_lever(
    company_slug: str,
    company: str,
    *,
    client: SafeHTTPClient | None = None,
) -> list[OpportunityIn]:
    """Fetch public Lever postings for a company slug."""
    entry = SourceEntry(provider="lever", company=company, board_slug=company_slug)
    jobs = await _provider.fetch(entry, FetchContext(client=client))
    return [job.to_opportunity() for job in jobs]
