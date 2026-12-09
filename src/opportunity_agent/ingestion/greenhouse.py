import httpx

from ..models import OpportunityIn


async def fetch_greenhouse(board_token: str, company: str) -> list[OpportunityIn]:
    """Fetch a public Greenhouse board. Use only for boards you are permitted to query."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        payload = response.json()
    items = []
    for job in payload.get("jobs", []):
        location = (job.get("location") or {}).get("name", "Unspecified")
        items.append(OpportunityIn(title=job.get("title", "Untitled"), company=company,
            description=(job.get("content") or "")[:12000], url=job.get("absolute_url"),
            source=f"greenhouse:{board_token}", opportunity_type="job", location=location,
            employment_type="Unspecified"))
    return items
