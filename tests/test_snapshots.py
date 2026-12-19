import asyncio

import httpx

from opportunity_agent.api import main as api_main
from opportunity_agent.http.client import SafeHTTPClient
from opportunity_agent.models import ListingIdentity
from opportunity_agent.providers import (
    FetchContext,
    FetchResult,
    GreenhouseProvider,
    Job,
    LeverProvider,
    Provider,
    ProviderRegistry,
    SourceEntry,
)


def _resolver():
    async def resolve(host, port):
        return ["93.184.216.34"]

    return resolve


async def _noop_sleep(seconds):
    return None


def _mock_client(payload, **kwargs):
    return SafeHTTPClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
        resolver=_resolver(),
        sleep=_noop_sleep,
        **kwargs,
    )


def _greenhouse_row(posting_id):
    return {
        "id": str(posting_id),
        "title": "ML Engineer",
        "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{posting_id}",
        "content": "<p>Build Python systems</p>",
        "location": {"name": "Remote"},
    }


def test_greenhouse_snapshot_counts_rejected_rows():
    payload = {"jobs": [_greenhouse_row(1), _greenhouse_row(2), {"title": "no URL"}]}

    async def run():
        client = _mock_client(payload, allowed_hosts=("boards-api.greenhouse.io",))
        snapshot = await GreenhouseProvider().fetch_snapshot(
            SourceEntry(provider="greenhouse", company="Acme", board_slug="acme"),
            FetchContext(client=client),
        )
        assert len(snapshot.jobs) == 2
        assert snapshot.rows_seen == 3
        assert snapshot.rejected_rows == 1
        assert snapshot.complete is False

    asyncio.run(run())


def test_greenhouse_empty_board_is_complete_snapshot():
    async def run():
        client = _mock_client({"jobs": []}, allowed_hosts=("boards-api.greenhouse.io",))
        snapshot = await GreenhouseProvider().fetch_snapshot(
            SourceEntry(provider="greenhouse", company="Acme", board_slug="acme"),
            FetchContext(client=client),
        )
        assert snapshot.jobs == []
        assert snapshot.rows_seen == 0
        assert snapshot.rejected_rows == 0
        assert snapshot.complete is True

    asyncio.run(run())


def test_lever_snapshot_counts_rejected_rows():
    payload = [
        {"text": "Engineer", "hostedUrl": "https://jobs.lever.co/acme/1",
         "descriptionPlain": "Build things"},
        {"text": "broken row"},
        "not even an object",
    ]

    async def run():
        client = _mock_client(payload, allowed_hosts=("api.lever.co",))
        snapshot = await LeverProvider().fetch_snapshot(
            SourceEntry(provider="lever", company="Acme", board_slug="acme"),
            FetchContext(client=client),
        )
        assert len(snapshot.jobs) == 1
        assert snapshot.rows_seen == 3
        assert snapshot.rejected_rows == 2
        assert snapshot.complete is False
        # Plain fetch() keeps its old contract.
        client2 = _mock_client(payload, allowed_hosts=("api.lever.co",))
        jobs = await LeverProvider().fetch(
            SourceEntry(provider="lever", company="Acme", board_slug="acme"),
            FetchContext(client=client2),
        )
        assert len(jobs) == 1

    asyncio.run(run())


class _SnapshotProvider(Provider):
    id = "fake"
    host_patterns = ("fake.example",)

    def __init__(self):
        self.snapshot = FetchResult(jobs=[], complete=True, rows_seen=0)

    async def fetch(self, entry: SourceEntry, ctx=None) -> list[Job]:
        return list(self.snapshot.jobs)

    async def fetch_snapshot(self, entry: SourceEntry, ctx=None) -> FetchResult:
        return self.snapshot


def _job(posting_id):
    return Job(
        title="ML Engineer",
        url=f"https://fake.example/jobs/{posting_id}",
        company="Acme",
        locations=["Remote"],
        description="Build Python systems",
        listing_identity=ListingIdentity(
            ats_provider="fake", board_slug="acme", posting_id=str(posting_id)
        ),
        source_metadata={"provider": "fake", "source": "fake:acme"},
    )


def _seed_listing(client, posting_id):
    response = client.post("/opportunities", json={
        "title": "ML Engineer", "company": "Acme", "description": "Build Python systems",
        "url": f"https://fake.example/jobs/{posting_id}", "opportunity_type": "job",
        "location": "Remote", "skills": [], "source": "fake:acme",
    })
    assert response.status_code == 200


def _status_by_url(client):
    return {r["url"]: r["status"] for r in client.get("/opportunities?limit=500").json()}


def test_incomplete_snapshot_never_closes_listings(client, monkeypatch):
    provider = _SnapshotProvider()
    registry = ProviderRegistry()
    registry.register(provider)
    monkeypatch.setattr(api_main, "registry", registry)
    _seed_listing(client, 99)

    provider.snapshot = FetchResult(
        jobs=[_job(1)], complete=False, rejected_rows=2, rows_seen=3
    )
    result = client.post(
        "/ingest", json={"provider": "fake", "company": "Acme", "board_or_slug": "acme"}
    ).json()
    assert result["snapshot_complete"] is False
    assert result["rejected_rows"] == 2
    assert result["closed"] == 0
    assert _status_by_url(client)["https://fake.example/jobs/99"] == "active"


def test_complete_empty_snapshot_closes_listings(client, monkeypatch):
    provider = _SnapshotProvider()
    registry = ProviderRegistry()
    registry.register(provider)
    monkeypatch.setattr(api_main, "registry", registry)
    _seed_listing(client, 99)

    provider.snapshot = FetchResult(jobs=[], complete=True, rejected_rows=0, rows_seen=0)
    result = client.post(
        "/ingest", json={"provider": "fake", "company": "Acme", "board_or_slug": "acme"}
    ).json()
    assert result["snapshot_complete"] is True
    assert result["closed"] == 1
    assert _status_by_url(client)["https://fake.example/jobs/99"] == "closed"
