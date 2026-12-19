import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from opportunity_agent.api import main as api_main
from opportunity_agent.api.main import create_app
from opportunity_agent.config import settings
from opportunity_agent.http.client import SafeHTTPClient
from opportunity_agent.http.errors import MalformedResponseError
from opportunity_agent.http.providers import ProviderInputError
from opportunity_agent.ingestion.greenhouse import fetch_greenhouse
from opportunity_agent.ingestion.lever import fetch_lever
from opportunity_agent.models import ListingIdentity
from opportunity_agent.providers import (
    FetchContext,
    GreenhouseProvider,
    Job,
    LeverProvider,
    Provider,
    ProviderParseError,
    ProviderRegistry,
    SourceEntry,
    UnknownProviderError,
    fetch_jobs,
)


def _resolver(addresses=("93.184.216.34",)):
    async def resolve(host, port):
        return list(addresses)

    return resolve


async def _noop_sleep(seconds):
    return None


def _mock_client(handler, **kwargs):
    return SafeHTTPClient(
        transport=httpx.MockTransport(handler),
        resolver=_resolver(),
        sleep=_noop_sleep,
        **kwargs,
    )


def _greenhouse_payload():
    return {
        "jobs": [
            {
                "title": "  Staff ML Engineer  ",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/123",
                "content": "<p>Build ingestion pipelines</p>",
                "location": {"name": "Bengaluru", "country": "India"},
                "offices": [{"name": "Remote"}, {"name": "Bengaluru"}],
                "metadata": [{"name": "Employment Type", "value": ["Full-time"]}],
                "workplace_type": "hybrid",
                "language": "en",
                "first_published": "2026-01-02T03:04:05Z",
                "requisition_id": "req-9",
                "pay_input_ranges": [
                    {
                        "min_cents": 10_000_000,
                        "max_cents": 15_000_000,
                        "currency_type": "USD",
                        "interval": "year",
                    }
                ],
            }
        ]
    }


def _lever_payload():
    return [
        {
            "text": "Applied AI Engineer",
            "hostedUrl": "https://jobs.lever.co/acme/abc-123",
            "descriptionPlain": "Build AI products",
            "createdAt": 1_735_689_600_000,
            "categories": {
                "location": "Remote",
                "allLocations": [{"name": "New York"}, {"name": "Remote"}],
                "country": "United States",
                "commitment": "Full-time",
                "language": "en-US",
                "requisitionId": "req-42",
            },
            "salaryRange": {
                "min": 120_000,
                "max": 160_000,
                "currency": "USD",
                "interval": "year",
            },
            "workplaceType": "Remote",
        }
    ]


def test_registry_lookup_detection_and_registration_errors():
    registry = ProviderRegistry()
    greenhouse = GreenhouseProvider()
    lever = LeverProvider()
    registry.register(greenhouse)
    registry.register(lever)

    assert registry.ids() == ["greenhouse", "lever"]
    assert registry.get(" GREENHOUSE ") is greenhouse
    assert registry.resolve({"provider": "lever"}).id == "lever"
    assert registry.resolve({"url": "https://boards.greenhouse.io/acme"}).id == "greenhouse"
    assert registry.resolve({"url": "https://jobs.lever.co/acme"}).id == "lever"
    assert registry.detect({"url": "https://evil.test/acme"}) is None
    assert registry.detect({}) is None

    with pytest.raises(UnknownProviderError) as excinfo:
        registry.get("missing")
    assert isinstance(excinfo.value, ProviderInputError)
    assert "greenhouse" in str(excinfo.value) and "lever" in str(excinfo.value)

    with pytest.raises(UnknownProviderError):
        registry.resolve({"url": "https://evil.test/acme"})

    with pytest.raises(ValueError, match="already registered"):
        registry.register(GreenhouseProvider())

    replacement = GreenhouseProvider()
    registry.register(replacement, replace=True)
    assert registry.get("greenhouse") is replacement


def test_greenhouse_normalizes_job_contract_fields():
    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json=_greenhouse_payload()),
            allowed_hosts=("boards-api.greenhouse.io",),
        )
        jobs = await fetch_jobs(
            {"provider": "greenhouse", "company": "Acme", "board_slug": "acme"},
            FetchContext(client=client, fetched_at=datetime(2026, 2, 3, tzinfo=UTC)),
        )
        assert len(jobs) == 1
        job = jobs[0]
        assert job.title == "Staff ML Engineer"
        assert job.url == "https://boards.greenhouse.io/acme/jobs/123"
        assert job.company == "Acme"
        assert job.locations == ["Bengaluru", "Remote"]
        assert job.country == "India"
        assert job.posted_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert job.employment_type == "Full-time"
        assert job.workplace_type == "hybrid"
        assert job.salary == "USD 100000 - 150000 per year"
        assert job.language == "en"
        assert job.description == "<p>Build ingestion pipelines</p>"
        assert job.listing_identity == ListingIdentity(
            ats_provider="greenhouse", board_slug="acme", posting_id="123"
        )
        assert job.requisition_id == "req-9"
        assert job.source_metadata["provider"] == "greenhouse"
        assert job.source_metadata["board_slug"] == "acme"
        assert job.source_metadata["source"] == "greenhouse:acme"
        assert "boards-api.greenhouse.io/v1/boards/acme/jobs" in job.source_metadata["api_url"]
        assert job.source_metadata["fetched_at"] == "2026-02-03T00:00:00+00:00"

    asyncio.run(run())


def test_lever_normalizes_job_contract_fields():
    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json=_lever_payload()),
            allowed_hosts=("api.lever.co",),
        )
        jobs = await fetch_jobs(
            {"provider": "lever", "company": "Acme", "board_slug": "acme"},
            FetchContext(client=client),
        )
        assert len(jobs) == 1
        job = jobs[0]
        assert job.title == "Applied AI Engineer"
        assert job.url == "https://jobs.lever.co/acme/abc-123"
        assert job.company == "Acme"
        assert job.locations == ["New York", "Remote"]
        assert job.country == "United States"
        assert job.posted_at == datetime(2025, 1, 1, tzinfo=UTC)
        assert job.employment_type == "Full-time"
        assert job.workplace_type == "Remote"
        assert job.salary == "USD 120000 - 160000 per year"
        assert job.language == "en-US"
        assert job.description == "Build AI products"
        assert job.listing_identity == ListingIdentity(
            ats_provider="lever", board_slug="acme", posting_id="abc-123"
        )
        assert job.requisition_id == "req-42"
        assert job.source_metadata["source"] == "lever:acme"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("provider", "payload"),
    [("greenhouse", {"jobs": []}), ("lever", [])],
)
def test_empty_provider_container_returns_empty_list(provider, payload):
    async def run():
        client = _mock_client(lambda request: httpx.Response(200, json=payload))
        jobs = await fetch_jobs(
            {"provider": provider, "company": "Acme", "board_slug": "acme"},
            FetchContext(client=client),
        )
        assert jobs == []

    asyncio.run(run())


@pytest.mark.parametrize(
    ("provider", "payload", "expected_fragments"),
    [
        ("greenhouse", ["not", "an", "object"], ["object", "'jobs'", "list(len=3)"]),
        ("greenhouse", {"unexpected": True}, ["'jobs'", "unexpected"]),
        ("greenhouse", {"jobs": {"a": 1}}, ["'jobs'", "list", "object(keys=['a'])"]),
        ("lever", {"unexpected": True}, ["list", "object(keys=['unexpected'])"]),
        ("lever", "not-a-list", ["list", "str(len=10)"]),
    ],
)
def test_unexpected_envelope_raises_descriptive_parse_error(provider, payload, expected_fragments):
    async def run():
        client = _mock_client(lambda request: httpx.Response(200, json=payload))
        with pytest.raises(ProviderParseError) as excinfo:
            await fetch_jobs(
                {"provider": provider, "company": "Acme", "board_slug": "acme"},
                FetchContext(client=client),
            )
        error = excinfo.value
        assert isinstance(error, MalformedResponseError)
        assert error.code == "provider_parse_error"
        message = str(error)
        for fragment in expected_fragments:
            assert fragment in message

    asyncio.run(run())


def test_malformed_rows_are_filtered_individually_without_failing_source():
    greenhouse_payload = {
        "jobs": [
            None,
            "not-a-dict",
            123,
            {"title": "Missing URL"},
            {"title": "HTTP URL", "absolute_url": "http://boards.greenhouse.io/acme/jobs/2"},
            {
                "title": "Bad content type",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/3",
                "content": {"html": "nope"},
            },
            {
                "title": "No host",
                "absolute_url": "https://",
                "content": "nope",
            },
            _greenhouse_payload()["jobs"][0],
        ]
    }
    lever_payload = [
        None,
        "bad",
        {"text": "Missing URL"},
        {"text": "HTTP URL", "hostedUrl": "http://jobs.lever.co/acme/2"},
        {"text": "Bad description", "hostedUrl": "https://jobs.lever.co/acme/3", "descriptionPlain": 5},
        {"text": "No host", "hostedUrl": "https://", "descriptionPlain": "x"},
        _lever_payload()[0],
    ]

    async def run():
        greenhouse_client = _mock_client(
            lambda request: httpx.Response(200, json=greenhouse_payload),
            allowed_hosts=("boards-api.greenhouse.io",),
        )
        greenhouse_jobs = await fetch_jobs(
            {"provider": "greenhouse", "company": "Acme", "board_slug": "acme"},
            FetchContext(client=greenhouse_client),
        )
        assert [job.title for job in greenhouse_jobs] == ["Staff ML Engineer"]

        lever_client = _mock_client(
            lambda request: httpx.Response(200, json=lever_payload),
            allowed_hosts=("api.lever.co",),
        )
        lever_jobs = await fetch_jobs(
            {"provider": "lever", "company": "Acme", "board_slug": "acme"},
            FetchContext(client=lever_client),
        )
        assert [job.title for job in lever_jobs] == ["Applied AI Engineer"]

    asyncio.run(run())


def test_provider_description_is_not_truncated_by_cleanup_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_description_chars", 50)
    long_description = "x" * 10_000
    payload = [
        {
            "text": "AI Engineer",
            "hostedUrl": "https://jobs.lever.co/acme/1",
            "descriptionPlain": long_description,
        }
    ]

    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json=payload),
            allowed_hosts=("api.lever.co",),
        )
        jobs = await fetch_jobs(
            {"provider": "lever", "company": "Acme", "board_slug": "acme"},
            FetchContext(client=client),
        )
        assert len(jobs[0].description) == 10_000
        assert jobs[0].to_opportunity().description == long_description

    asyncio.run(run())


def test_source_entry_aliases_and_ingestion_wrappers_delegate_to_providers():
    entry = SourceEntry.model_validate(
        {"provider": "greenhouse", "board_or_slug": "acme", "company": "Acme"}
    )
    assert entry.board_slug == "acme"
    assert entry.board_or_slug == "acme"

    async def run():
        greenhouse_client = _mock_client(
            lambda request: httpx.Response(200, json=_greenhouse_payload()),
            allowed_hosts=("boards-api.greenhouse.io",),
        )
        items = await fetch_greenhouse("acme", "Acme", client=greenhouse_client)
        assert items[0].source == "greenhouse:acme"
        assert items[0].listing_identity is not None
        assert items[0].listing_identity.posting_id == "123"
        assert items[0].locations == ["Bengaluru", "Remote"]

        lever_client = _mock_client(
            lambda request: httpx.Response(200, json=_lever_payload()),
            allowed_hosts=("api.lever.co",),
        )
        lever_items = await fetch_lever("acme", "Acme", client=lever_client)
        assert lever_items[0].source == "lever:acme"
        assert lever_items[0].salary == "USD 120000 - 160000 per year"
        assert lever_items[0].listing_identity is not None
        assert lever_items[0].listing_identity.posting_id == "abc-123"

    asyncio.run(run())


class _FakeProvider(Provider):
    id = "fake"
    host_patterns = ("fake.example",)

    async def fetch(self, entry: SourceEntry, ctx: FetchContext | None = None) -> list[Job]:
        slug = entry.board_slug or "detected"
        return [
            Job(
                title="ML Platform Engineer",
                url=f"https://fake.example/jobs/{slug}/77",
                company=entry.company,
                locations=["Remote", "Berlin"],
                country="Germany",
                posted_at=datetime(2026, 3, 4, tzinfo=UTC),
                employment_type="Contract",
                workplace_type="remote",
                salary="EUR 90000+",
                language="en",
                description="Build evaluation platforms",
                listing_identity=ListingIdentity(
                    ats_provider=self.id, board_slug=slug, posting_id="77"
                ),
                requisition_id="req-77",
                source_metadata={"provider": self.id, "source": f"{self.id}:{slug}"},
            )
        ]


def test_api_ingest_uses_registry_persists_normalized_fields_and_detects_url(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'providers.db'}")
    test_registry = ProviderRegistry()
    test_registry.register(_FakeProvider())
    monkeypatch.setattr(api_main, "registry", test_registry)

    with TestClient(create_app()) as client:
        response = client.post(
            "/ingest",
            json={"provider": "fake", "company": "Acme", "board_or_slug": "acme"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "provider": "fake", "fetched": 1, "rows_seen": 1, "rejected_rows": 0,
            "snapshot_complete": True, "created": 1, "updated": 0, "closed": 0,
        }

        detected = client.post(
            "/ingest",
            json={"company": "Beta", "url": "https://fake.example/board"},
        )
        assert detected.status_code == 200
        assert detected.json()["created"] == 1

        rows = client.get("/opportunities").json()
        assert len(rows) == 2
        row = next(r for r in rows if r["company"] == "Acme")
        assert row["locations"] == ["Remote", "Berlin"]
        assert row["country"] == "Germany"
        assert row["workplace_type"] == "remote"
        assert row["salary"] == "EUR 90000+"
        assert row["language"] == "en"
        assert row["requisition_id"] == "req-77"
        assert row["listing_identity"] == {
            "ats_provider": "fake",
            "board_slug": "acme",
            "posting_id": "77",
        }
        assert row["source_metadata"]["source"] == "fake:acme"

        ranked = client.post(
            "/rank?limit=10",
            json={"headline": "ML Engineer", "skills": ["Python", "RAG"]},
        )
        assert ranked.status_code == 200
        assert len(ranked.json()) == 2
        assert ranked.json()[0]["opportunity"]["listing_identity"]["ats_provider"] == "fake"
