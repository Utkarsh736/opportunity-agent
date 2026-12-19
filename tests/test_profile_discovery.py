import asyncio

from opportunity_agent import db
from opportunity_agent.api import main as api_main
from opportunity_agent.config import settings
from opportunity_agent.models import ListingIdentity
from opportunity_agent.providers import Job, Provider, ProviderRegistry, SourceEntry


def _profile_payload(**overrides):
    payload = {
        "profile": {
            "headline": "Applied AI/ML Engineer",
            "skills": ["Python", "RAG"],
            "experience": "LLM applications",
            "preferred_roles": ["AI/ML Engineer"],
        },
        "sources": [],
    }
    payload.update(overrides)
    return payload


def _opportunity(**overrides):
    payload = {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
    }
    payload.update(overrides)
    return payload


class _FakeProvider(Provider):
    id = "fake"
    host_patterns = ("fake.example",)

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        slug = entry.board_slug or "detected"
        return [
            Job(
                title="AI/ML Engineer",
                url=f"https://fake.example/jobs/{slug}/77",
                company=entry.company,
                locations=["Remote"],
                employment_type="Full-time",
                workplace_type="remote",
                description="Build Python RAG systems",
                listing_identity=ListingIdentity(
                    ats_provider=self.id, board_slug=slug, posting_id="77"
                ),
                source_metadata={"provider": self.id, "source": f"{self.id}:{slug}"},
            )
        ]


def test_profile_roundtrip_and_404(client):
    assert client.get("/profile").status_code == 404
    saved = client.put("/profile", json=_profile_payload())
    assert saved.status_code == 200
    body = saved.json()
    assert body["profile"]["headline"] == "Applied AI/ML Engineer"
    assert body["updated_at"]
    fetched = client.get("/profile").json()
    assert fetched["profile"]["skills"] == ["Python", "RAG"]

    # Saving again overwrites the single stored profile.
    client.put("/profile", json=_profile_payload(
        profile={**_profile_payload()["profile"], "headline": "Data Scientist"}))
    assert client.get("/profile").json()["profile"]["headline"] == "Data Scientist"


def test_workflow_uses_stored_profile_when_omitted(client):
    client.put("/profile", json=_profile_payload())
    client.post("/opportunities", json=_opportunity())
    response = client.post("/workflow/run", json={"limit": 10})
    assert response.status_code == 200
    assert response.json()["ranked_count"] == 1


def test_workflow_without_profile_anywhere_is_422(client):
    response = client.post("/workflow/run", json={"sources": []})
    assert response.status_code == 422


def test_discovery_run_uses_stored_sources(client, monkeypatch):
    registry = ProviderRegistry()
    registry.register(_FakeProvider())
    monkeypatch.setattr(api_main, "registry", registry)
    client.put("/profile", json=_profile_payload(sources=[
        {"provider": "fake", "company": "Acme", "board_or_slug": "acme"},
    ]))
    response = client.post("/discovery/run", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["sources"] == [
        {"provider": "fake", "fetched": 1, "rows_seen": 1, "rejected_rows": 0,
         "snapshot_complete": True, "created": 1, "updated": 0, "closed": 0}
    ]
    assert body["ranked_count"] == 1
    assert body["results"][0]["opportunity"]["company"] == "Acme"

    # A second pass updates rather than duplicating, still one listing.
    again = client.post("/discovery/run", json={}).json()
    assert again["sources"][0]["updated"] == 0
    assert again["ranked_count"] == 1


def test_discovery_once_without_stored_profile(client):
    assert asyncio.run(api_main._discovery_once()) is None


def test_discovery_loop_repeats_and_survives_failures(tmp_path, monkeypatch):
    # The loop logs failures to the events table; give it an initialized DB
    # instead of relying on whatever the ambient DATABASE_URL points at.
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'loop.db'}")
    db.init_db()
    calls = []
    real_sleep = asyncio.sleep

    async def fake_once():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    async def fake_sleep(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(api_main, "_discovery_once", fake_once)
    monkeypatch.setattr(api_main.asyncio, "sleep", fake_sleep)

    async def run():
        task = asyncio.create_task(api_main._discovery_loop(60))
        try:
            for _ in range(50):
                await real_sleep(0.01)
                if len(calls) >= 2:
                    break
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(run())
    assert len(calls) >= 2
