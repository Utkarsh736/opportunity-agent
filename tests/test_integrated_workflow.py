"""End-to-end P0 workflow: profile -> discover -> repeat -> update -> rank
-> draft -> track -> restart/persistence, through the real API surface."""

from fastapi.testclient import TestClient

from opportunity_agent.api import main as api_main
from opportunity_agent.api.main import create_app
from opportunity_agent.models import ListingIdentity
from opportunity_agent.providers import Job, Provider, ProviderRegistry, SourceEntry


class _FakeProvider(Provider):
    id = "fake"
    host_patterns = ("fake.example",)

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        return [
            Job(
                title="AI/ML Engineer",
                url="https://fake.example/jobs/acme/77",
                company=entry.company,
                locations=["Remote"],
                employment_type="Full-time",
                workplace_type="remote",
                description="Build Python and PyTorch RAG systems",
                listing_identity=ListingIdentity(
                    ats_provider="fake", board_slug=entry.board_slug, posting_id="77"
                ),
                source_metadata={"provider": "fake", "source": f"fake:{entry.board_slug}"},
            )
        ]


def test_full_p0_workflow_including_restart_persistence(client, monkeypatch):
    registry = ProviderRegistry()
    registry.register(_FakeProvider())
    monkeypatch.setattr(api_main, "registry", registry)

    # 1. Save profile (with its discovery source).
    saved = client.put("/profile", json={
        "profile": {
            "headline": "Applied AI/ML Engineer",
            "skills": ["Python", "PyTorch", "RAG"],
            "experience": "Built LLM applications",
            "preferred_roles": ["AI/ML Engineer"],
            "location_preferences": ["Remote"],
        },
        "sources": [{"provider": "fake", "company": "Acme", "board_or_slug": "acme"}],
    })
    assert saved.status_code == 200

    # 2. Discover listings from the stored profile/sources.
    first = client.post("/discovery/run", json={}).json()
    assert first["sources"][0]["created"] == 1
    assert first["ranked_count"] == 1
    opportunity_id = first["results"][0]["opportunity"]["id"]

    # 3. Repeat discovery: identical snapshot, nothing created or updated.
    repeat = client.post("/discovery/run", json={}).json()
    assert repeat["sources"][0]["created"] == 0
    assert repeat["sources"][0]["updated"] == 0
    assert repeat["ranked_count"] == 1

    # 4. Update the listing (changed description + compensation).
    updated = client.post("/opportunities", json={
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems; now with Go services",
        "url": "https://fake.example/jobs/acme/77",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
        "salary": "USD 150k",
        "source": "fake:acme",
    })
    assert updated.json()["status"] == "updated"

    # 5. Rank results with the stored profile's preferences.
    ranked = client.post("/rank", json={
        "skills": ["Python", "PyTorch", "RAG"],
        "preferred_roles": ["AI/ML Engineer"],
        "location_preferences": ["Remote"],
    }).json()
    assert len(ranked) == 1
    assert ranked[0]["match"]["preference_scores"]["location"] == 1.0
    assert ranked[0]["opportunity"]["salary"] == "USD 150k"

    # 6. Draft an application (no LLM configured -> local template).
    draft = client.post(
        "/applications/draft", json={"opportunity_id": opportunity_id}
    ).json()
    assert draft["source"] == "template"
    assert "Acme" in draft["draft"]
    assert "Python" in draft["draft"]

    # 7. Track the application through the pipeline.
    application = client.post("/applications", json={
        "opportunity_id": opportunity_id, "status": "applied", "notes": "Sent draft",
    }).json()
    assert application["applied_at"]
    moved = client.patch(
        f"/applications/{application['id']}", json={"status": "interview"}
    ).json()
    assert moved["status"] == "interview"

    # 8. Restart (fresh app/TestClient on the same DB) and verify persistence.
    with TestClient(create_app()) as restarted:
        profile = restarted.get("/profile").json()
        assert profile["profile"]["skills"] == ["Python", "PyTorch", "RAG"]
        assert profile["sources"][0]["provider"] == "fake"

        opportunities = restarted.get("/opportunities").json()
        assert len(opportunities) == 1
        assert opportunities[0]["description"].endswith("now with Go services")
        assert opportunities[0]["status"] == "active"

        applications = restarted.get("/applications").json()
        assert len(applications) == 1
        assert applications[0]["status"] == "interview"
        assert applications[0]["applied_at"]

        status = restarted.get("/discovery/status").json()
        assert status["stored_profile"] is True
        assert status["last_successful_run"] is not None
