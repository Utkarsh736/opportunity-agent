import asyncio

import httpx
import pytest

from opportunity_agent.http.client import (
    SafeHTTPClient,
    _PinnedNetworkBackend,
    _Redirect,
    parse_retry_after,
)
from opportunity_agent.http.errors import (
    BlockedAddressError,
    BlockedHostError,
    HTTPStatusError,
    InvalidURLError,
    MalformedJSONError,
    MalformedResponseError,
    NetworkError,
    RedirectNotAllowedError,
    RequestTimeoutError,
    ResponseTooLargeError,
    TooManyRedirectsError,
)


def _resolver(addresses):
    async def resolve(host, port):
        return list(addresses)

    return resolve


async def _noop_sleep(seconds):
    return None


def _client(handler, *, resolver_addresses=("93.184.216.34",), **kwargs):
    return SafeHTTPClient(
        transport=httpx.MockTransport(handler),
        resolver=_resolver(resolver_addresses),
        sleep=_noop_sleep,
        **kwargs,
    )


def test_https_only_blocks_http():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    async def run():
        async with _client(handler) as client:
            with pytest.raises(InvalidURLError):
                await client.get("http://example.com/")
        assert calls == []

    asyncio.run(run())


def test_private_ip_blocked_without_sending():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    async def run():
        async with _client(handler, resolver_addresses=("127.0.0.1",)) as client:
            with pytest.raises(BlockedAddressError):
                await client.get("https://example.com/")
        assert calls == []

    asyncio.run(run())


def test_mixed_dns_answer_blocked():
    async def run():
        async with _client(
            lambda request: httpx.Response(200),
            resolver_addresses=("93.184.216.34", "169.254.169.254"),
        ) as client:
            with pytest.raises(BlockedAddressError):
                await client.get("https://example.com/")

    asyncio.run(run())


def test_redirect_rejected_by_default():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://example.com/other"})

    async def run():
        async with _client(handler) as client:
            with pytest.raises(RedirectNotAllowedError):
                await client.get("https://example.com/start")
        assert calls == ["https://example.com/start"]

    asyncio.run(run())


def test_redirect_without_location_is_malformed():
    async def run():
        async with _client(lambda request: httpx.Response(302)) as client:
            with pytest.raises(MalformedResponseError):
                await client.get("https://example.com/start")

    asyncio.run(run())


def test_manual_redirect_revalidates_host_scheme_and_cap():
    seen = []

    def make_handler(location):
        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(302, headers={"Location": location})

        return handler

    async def run():
        def final_handler(request):
            seen.append(str(request.url))
            if request.url.path == "/start":
                return httpx.Response(302, headers={"Location": "https://example.com/final"})
            return httpx.Response(200, json={"ok": True})

        async with _client(
            final_handler,
            allow_redirects=True,
            max_redirects=2,
        ) as client:
            response = await client.get("https://example.com/start")
        assert response.status_code == 200
        assert seen == ["https://example.com/start", "https://example.com/final"]

        seen.clear()
        async with _client(
            make_handler("https://127.0.0.1/secret"),
            allow_redirects=True,
            resolver_addresses=("93.184.216.34",),
        ) as client:
            with pytest.raises(BlockedAddressError):
                await client.get("https://example.com/start")

        seen.clear()
        async with _client(
            make_handler("http://example.com/downgrade"),
            allow_redirects=True,
        ) as client:
            with pytest.raises(InvalidURLError):
                await client.get("https://example.com/start")

        async with _client(
            make_handler("https://evil.test/escape"),
            allowed_hosts=("example.com",),
            allow_redirects=True,
        ) as client:
            with pytest.raises(BlockedHostError):
                await client.get("https://example.com/start")

        async with _client(
            make_handler("https://example.com/loop"),
            allow_redirects=True,
            max_redirects=2,
        ) as client:
            with pytest.raises(TooManyRedirectsError):
                await client.get("https://example.com/start")

    asyncio.run(run())


def test_redirect_drops_sensitive_headers_on_cross_host():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": "https://other.example.com/final"})
        return httpx.Response(200, json={"ok": True})

    async def run():
        async with _client(handler, allow_redirects=True) as client:
            response = await client.get(
                "https://example.com/start", headers={"Authorization": "Bearer secret"}
            )
            assert response.status_code == 200
        assert seen[0][1] == "Bearer secret"
        assert seen[1][1] is None

    asyncio.run(run())


def test_follow_redirect_returns_final_response_when_200():
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200, json={"ok": True})

    async def run():
        async with _client(handler, allow_redirects=True) as client:
            payload = await client.get_json("https://example.com/start")
        assert payload == {"ok": True}

    asyncio.run(run())


def test_malformed_json_raises_structured_error():
    async def run():
        async with _client(lambda request: httpx.Response(200, content=b"{not json")) as client:
            response = await client.get("https://example.com/")
            with pytest.raises(MalformedJSONError):
                response.json()

    asyncio.run(run())


def test_oversized_body_by_content_length_and_stream():
    async def run():
        async with _client(
            lambda request: httpx.Response(200, content=b"x" * 20),
            max_bytes=10,
        ) as client:
            with pytest.raises(ResponseTooLargeError):
                await client.get("https://example.com/")

        async with _client(
            lambda request: httpx.Response(200, headers={"Content-Length": "100"}, content=b"x"),
            max_bytes=10,
        ) as client:
            with pytest.raises(ResponseTooLargeError):
                await client.get("https://example.com/")

    asyncio.run(run())


def test_batched_streaming_body_cap():
    class ChunkedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(5):
                yield b"1234"

    def handler(request):
        return httpx.Response(200, stream=ChunkedStream())

    async def run():
        async with _client(handler, max_bytes=10) as client:
            with pytest.raises(ResponseTooLargeError):
                await client.get("https://example.com/")

    asyncio.run(run())


def test_retries_429_with_retry_after_and_backoff():
    sleeps = []
    attempts = []

    def handler(request):
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(503, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    async def sleep(seconds):
        sleeps.append(seconds)

    async def run():
        client = SafeHTTPClient(
            transport=httpx.MockTransport(handler),
            resolver=_resolver(["93.184.216.34"]),
            sleep=sleep,
            max_retries=2,
        )
        async with client:
            response = await client.get("https://example.com/")
        assert response.json() == {"ok": True}
        assert len(attempts) == 3
        assert sleeps == [1.0, 1.0]

    asyncio.run(run())


def test_retry_after_is_bounded_and_bad_values_ignored():
    assert parse_retry_after("120", max_wait=5) == 5.0
    assert parse_retry_after("-3", max_wait=5) is None
    assert parse_retry_after("not-a-date", max_wait=5) is None
    assert parse_retry_after(None, max_wait=5) is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", max_wait=5) == 0.0


def test_timeout_retries_then_structured_error():
    attempts = []

    def handler(request):
        attempts.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    async def run():
        async with _client(handler, max_retries=1) as client:
            with pytest.raises(RequestTimeoutError):
                await client.get("https://example.com/")
        assert len(attempts) == 2

    asyncio.run(run())


def test_http_error_status_raises_structured_error():
    async def run():
        async with _client(lambda request: httpx.Response(404, json={"error": "nope"})) as client:
            response = await client.get("https://example.com/")
            with pytest.raises(HTTPStatusError) as exc_info:
                response.raise_for_status()
            assert exc_info.value.status_code == 404

    asyncio.run(run())


def test_network_failure_retries_then_structured_error():
    attempts = []

    def handler(request):
        attempts.append(1)
        raise httpx.ConnectError("refused", request=request)

    async def run():
        async with _client(handler, max_retries=1) as client:
            with pytest.raises(NetworkError):
                await client.get("https://example.com/")
        assert len(attempts) == 2

    asyncio.run(run())


def test_pinned_backend_connects_to_validated_ip_not_hostname():
    class FakeBackend:
        def __init__(self):
            self.hosts = []

        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            self.hosts.append((host, port))
            return "stream"

        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise AssertionError("must not connect unix sockets")

        async def sleep(self, seconds):
            return None

    fake = FakeBackend()
    backend = _PinnedNetworkBackend(_resolver(["93.184.216.34"]), backend=fake)

    async def run():
        stream = await backend.connect_tcp("example.com", 443)
        assert stream == "stream"
        assert fake.hosts == [("93.184.216.34", 443)]
        with pytest.raises(BlockedAddressError):
            await _PinnedNetworkBackend(_resolver(["10.0.0.1"]), backend=fake).connect_tcp(
                "example.com", 443
            )
        with pytest.raises(BlockedAddressError):
            await backend.connect_unix_socket("/tmp/sock")

    asyncio.run(run())


def test_redirect_type_dataclass_smoke():
    assert _Redirect("https://example.com", 302).status_code == 302
