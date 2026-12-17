import asyncio

import httpx
import pytest

from opportunity_agent.http.client import SafeHTTPClient
from opportunity_agent.http.errors import (
    BlockedAddressError,
    MalformedJSONError,
    MalformedResponseError,
    RedirectNotAllowedError,
    ResponseTooLargeError,
)
from opportunity_agent.http.providers import ProviderInputError
from opportunity_agent.ingestion.greenhouse import fetch_greenhouse
from opportunity_agent.ingestion.lever import fetch_lever


def _resolver(addresses):
    async def resolve(host, port):
        return list(addresses)

    return resolve


async def _noop_sleep(seconds):
    return None


def _mock_client(handler, *, resolver_addresses=("93.184.216.34",), **kwargs):
    return SafeHTTPClient(
        transport=httpx.MockTransport(handler),
        resolver=_resolver(resolver_addresses),
        sleep=_noop_sleep,
        **kwargs,
    )


def _greenhouse_payload():
    return {
        "jobs": [
            {
                "title": "ML Engineer",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                "content": "<p>Build ML systems</p>",
                "location": {"name": "Remote"},
            },
            {"title": "Broken", "absolute_url": "javascript:alert(1)"},
            "not-a-dict",
            {"title": "No URL"},
            {
                "title": "Data Scientist",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/2",
                "content": "<p>Analyze data</p>",
                "location": {"name": "India"},
            },
        ]
    }


def test_greenhouse_skips_bad_rows_and_returns_valid_ones():
    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json=_greenhouse_payload()),
            allowed_hosts=("boards-api.greenhouse.io",),
        )
        items = await fetch_greenhouse("acme", "Acme", client=client)
        assert [item.title for item in items] == ["ML Engineer", "Data Scientist"]
        assert items[0].source == "greenhouse:acme"

    asyncio.run(run())


def test_lever_skips_bad_rows_and_returns_valid_ones():
    payload = [
        {
            "text": "AI Engineer",
            "hostedUrl": "https://jobs.lever.co/acme/1",
            "descriptionPlain": "Build AI products",
            "categories": {"location": "Remote", "commitment": "Full-time"},
        },
        {"text": "Missing URL"},
        "bad",
        {"text": "Bad URL", "hostedUrl": "http://jobs.lever.co/acme/2"},
    ]

    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json=payload),
            allowed_hosts=("api.lever.co",),
        )
        items = await fetch_lever("acme", "Acme", client=client)
        assert [item.title for item in items] == ["AI Engineer"]
        assert items[0].employment_type == "Full-time"

    asyncio.run(run())


@pytest.mark.parametrize("fetcher", [fetch_greenhouse, fetch_lever])
def test_provider_rejects_redirect_by_default(fetcher):
    def handler(request):
        return httpx.Response(302, headers={"Location": "https://evil.test/steal"})

    async def run():
        client = _mock_client(handler)
        with pytest.raises(RedirectNotAllowedError):
            await fetcher("acme", "Acme", client=client)

    asyncio.run(run())


@pytest.mark.parametrize("fetcher", [fetch_greenhouse, fetch_lever])
def test_provider_blocks_private_ip(fetcher):
    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, json={}),
            resolver_addresses=("169.254.169.254",),
        )
        with pytest.raises(BlockedAddressError):
            await fetcher("acme", "Acme", client=client)

    asyncio.run(run())


@pytest.mark.parametrize("fetcher", [fetch_greenhouse, fetch_lever])
def test_provider_malformed_json(fetcher):
    async def run():
        client = _mock_client(lambda request: httpx.Response(200, content=b"not json"))
        with pytest.raises(MalformedJSONError):
            await fetcher("acme", "Acme", client=client)

    asyncio.run(run())


@pytest.mark.parametrize("fetcher", [fetch_greenhouse, fetch_lever])
def test_provider_oversized_body(fetcher):
    async def run():
        client = _mock_client(
            lambda request: httpx.Response(200, content=b"x" * 100),
            max_bytes=10,
        )
        with pytest.raises(ResponseTooLargeError):
            await fetcher("acme", "Acme", client=client)

    asyncio.run(run())


@pytest.mark.parametrize("fetcher", [fetch_greenhouse, fetch_lever])
def test_provider_malformed_payload_shape(fetcher):
    async def run():
        client = _mock_client(lambda request: httpx.Response(200, json={"unexpected": True}))
        with pytest.raises(MalformedResponseError):
            await fetcher("acme", "Acme", client=client)

    asyncio.run(run())


def test_provider_slug_validated_before_network():
    async def run():
        with pytest.raises(ProviderInputError):
            await fetch_greenhouse("../evil", "Acme")
        with pytest.raises(ProviderInputError):
            await fetch_lever("a/b", "Acme")

    asyncio.run(run())
