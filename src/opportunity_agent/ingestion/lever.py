import httpx

from ..models import OpportunityIn


async def fetch_lever(company_slug: str, company: str) -> list[OpportunityIn]:
    """Fetch public Lever postings for a company slug."""
    url = f"https://api.lever.co/v0/postings/{company_slug}?mode=json"
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        payload = response.json()
    return [OpportunityIn(title=x.get("text", "Untitled"), company=company,
        description=(x.get("descriptionPlain") or "")[:12000], url=x.get("hostedUrl"),
        source=f"lever:{company_slug}", opportunity_type="job",
        location=(x.get("categories") or {}).get("location", "Unspecified"),
        employment_type=(x.get("categories") or {}).get("commitment", "Unspecified")) for x in payload]
