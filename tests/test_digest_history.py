from opportunity_agent.api import main as api_main
from opportunity_agent.models import ListingIdentity
from opportunity_agent.providers import Job, Provider, ProviderRegistry, SourceEntry


class _FakeProvider(Provider):
    id = "fake"
    host_patterns = ("fake.example",)

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        return [
            Job(
                title="AI/ML Engineer",
                url="https://fake.example/jobs/1",
                company="Acme",
                locations=["Remote"],
                workplace_type="remote",
                description="Build Python RAG systems",
                listing_identity=ListingIdentity(
                    ats_provider="fake", board_slug=entry.board_slug, posting_id="1"
                ),
                source_metadata={"provider": "fake", "source": f"fake:{entry.board_slug}"},
            )
        ]


def _add_opportunity(client):
    return client.post("/opportunities", json={
        "title": "AI/ML Engineer", "company": "Acme",
        "description": "Build Python RAG systems",
        "url": "https://example.com/jobs/1", "opportunity_type": "job",
        "location": "Remote", "skills": ["Python"],
    }).json()["id"]


def test_history_empty_then_records_runs(client, monkeypatch):
    assert client.get("/discovery/history").json() == []

    registry = ProviderRegistry()
    registry.register(_FakeProvider())
    monkeypatch.setattr(api_main, "registry", registry)
    client.put("/profile", json={
        "profile": {"skills": ["Python"]},
        "sources": [{"provider": "fake", "company": "Acme", "board_or_slug": "acme"}],
    })
    client.post("/discovery/run", json={})

    history = client.get("/discovery/history").json()
    assert len(history) == 1
    event = history[0]
    assert event["event_type"] == "workflow_completed"
    assert event["created_at"]
    assert event["event_data"]["ranked"] == 1
    assert event["event_data"]["source_results"][0]["provider"] == "fake"
    assert event["event_data"]["source_results"][0]["created"] == 1


def test_digest_without_profile(client):
    opp_id = _add_opportunity(client)
    client.patch(f"/opportunities/{opp_id}/mark", json={"state": "shortlisted"})
    client.post("/applications", json={"opportunity_id": opp_id, "status": "saved"})

    digest = client.get("/digest").json()
    assert digest["new_listings_24h_count"] == 1
    assert digest["new_listings_24h"][0]["id"] == opp_id
    assert digest["shortlisted_count"] == 1
    assert digest["applications_by_status"] == {"saved": 1}
    assert digest["top_matches"] == []  # no stored profile yet
    assert digest["last_successful_run"] is None
    assert digest["generated_at"]


def test_digest_top_matches_use_stored_profile(client):
    opp_id = _add_opportunity(client)
    client.put("/profile", json={
        "profile": {
            "skills": ["Python"], "preferred_roles": ["AI/ML Engineer"],
            "location_preferences": ["Remote"],
        },
        "sources": [],
    })
    digest = client.get("/digest").json()
    assert len(digest["top_matches"]) == 1
    assert digest["top_matches"][0]["opportunity_id"] == opp_id
    assert digest["top_matches"][0]["score"] > 0
