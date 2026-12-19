import asyncio

from opportunity_agent import cli, db
from opportunity_agent.api import main as api_main
from opportunity_agent.config import settings
from opportunity_agent.models import ListingIdentity, ResumeProfile
from opportunity_agent.providers import Job, Provider, ProviderRegistry, SourceEntry


def _job(provider_id, slug="acme"):
    return Job(
        title="AI/ML Engineer",
        url=f"https://{provider_id}.example/jobs/1",
        company="Acme",
        locations=["Remote"],
        description="Build Python RAG systems",
        listing_identity=ListingIdentity(
            ats_provider=provider_id, board_slug=slug, posting_id="1"
        ),
        source_metadata={"provider": provider_id, "source": f"{provider_id}:{slug}"},
    )


class _GoodProvider(Provider):
    id = "good"
    host_patterns = ("good.example",)

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        return [_job("good")]


class _BadProvider(Provider):
    id = "bad"
    host_patterns = ("bad.example",)

    def __init__(self):
        self.fail = True

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        if self.fail:
            raise RuntimeError("source down")
        return [_job("bad")]


def _save_profile(client, sources):
    response = client.put("/profile", json={
        "profile": {"headline": "AI/ML Engineer", "skills": ["Python"]},
        "sources": sources,
    })
    assert response.status_code == 200


def test_status_without_profile_or_runs(client, monkeypatch):
    monkeypatch.setattr(settings, "discovery_interval_seconds", 3600)
    body = client.get("/discovery/status").json()
    assert body["stored_profile"] is False
    assert body["stored_sources"] == 0
    assert body["scheduler_enabled"] is True
    assert body["scheduler_interval_seconds"] == 3600
    assert body["last_successful_run"] is None
    assert body["last_failed_run"] is None


def test_status_reports_last_successful_run(client, monkeypatch):
    registry = ProviderRegistry()
    registry.register(_GoodProvider())
    monkeypatch.setattr(api_main, "registry", registry)
    _save_profile(client, [{"provider": "good", "company": "Acme", "board_or_slug": "acme"}])

    assert client.post("/discovery/run", json={}).status_code == 200
    body = client.get("/discovery/status").json()
    assert body["stored_profile"] is True
    assert body["stored_sources"] == 1
    assert body["last_successful_run"]["event_type"] == "workflow_completed"
    assert body["last_successful_run"]["event_data"]["ranked"] == 1
    assert body["last_successful_run"]["created_at"]


def test_failed_source_does_not_block_others_and_recovers(client, monkeypatch):
    bad = _BadProvider()
    registry = ProviderRegistry()
    registry.register(bad)
    registry.register(_GoodProvider())
    monkeypatch.setattr(api_main, "registry", registry)
    _save_profile(client, [
        {"provider": "bad", "company": "Bad Co", "board_or_slug": "badco"},
        {"provider": "good", "company": "Acme", "board_or_slug": "acme"},
    ])

    first = client.post("/discovery/run", json={}).json()
    by_provider = {s["provider"]: s for s in first["sources"]}
    assert by_provider["bad"]["error"] == "RuntimeError"
    assert by_provider["good"]["fetched"] == 1
    assert first["ranked_count"] == 1

    # Source recovers; its listings flow in on the next pass.
    bad.fail = False
    second = client.post("/discovery/run", json={}).json()
    by_provider = {s["provider"]: s for s in second["sources"]}
    assert by_provider["bad"]["fetched"] == 1
    assert second["ranked_count"] == 2


class _SlowProvider(Provider):
    id = "slow"
    host_patterns = ("slow.example",)

    def __init__(self):
        self.release = asyncio.Event()
        self.calls = 0
        self.active = 0
        self.max_active = 0

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await self.release.wait()
        finally:
            self.active -= 1
        return [_job("slow")]


def test_concurrent_discovery_runs_are_serialized(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'serial.db'}")
    db.init_db()
    provider = _SlowProvider()
    registry = ProviderRegistry()
    registry.register(provider)
    monkeypatch.setattr(api_main, "registry", registry)
    db.save_search_profile(
        ResumeProfile(skills=["Python"]).model_dump(mode="json"),
        [{"provider": "slow", "company": "Acme", "board_or_slug": "acme"}],
    )

    async def run():
        first = asyncio.create_task(api_main._discovery_once())
        second = asyncio.create_task(api_main._discovery_once())
        try:
            for _ in range(100):
                await asyncio.sleep(0.01)
                if provider.calls >= 1:
                    break
            await asyncio.sleep(0.05)
            assert provider.calls == 1  # second run is queued, not racing
            provider.release.set()
            results = await asyncio.gather(first, second)
        finally:
            provider.release.set()
        return results

    results = asyncio.run(run())
    assert provider.calls == 2
    assert provider.max_active == 1
    assert all(r is not None and r["ranked_count"] == 1 for r in results)


def test_cli_discover_prints_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'cli.db'}")

    async def fake_discovery(limit=100, explain_top_n=0):
        assert (limit, explain_top_n) == (100, 0)
        return {
            "sources": [{"provider": "good", "fetched": 3}],
            "ranked_count": 2,
            "llm_explanations": 0,
            "results": [{"opportunity": {"title": "big payload"}}],
        }

    monkeypatch.setattr(cli, "_discovery_once", fake_discovery)
    assert cli.main(["discover"]) == 0
    out = capsys.readouterr().out
    assert '"ranked_count": 2' in out
    assert "big payload" not in out  # summary only, not full results


def test_cli_discover_without_profile_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'cli.db'}")

    async def fake_discovery(limit=100, explain_top_n=0):
        return None

    monkeypatch.setattr(cli, "_discovery_once", fake_discovery)
    assert cli.main(["discover"]) == 2
    assert "No stored search profile" in capsys.readouterr().err
