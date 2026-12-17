"""SSRF-safe, size-capped, redirect-revalidating outbound HTTP client."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from .errors import (
    BlockedAddressError,
    HTTPStatusError,
    MalformedJSONError,
    MalformedResponseError,
    NetworkError,
    RedirectNotAllowedError,
    RequestTimeoutError,
    ResponseTooLargeError,
    SafeHTTPError,
    TooManyRedirectsError,
)
from .ssrf import resolve_public_addresses, validate_address_list, validate_outbound_url

RedirectResolver = Callable[[str, int], Awaitable[list[str]]]
SleepFunc = Callable[[float], Awaitable[Any]]

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_SENSITIVE_HEADERS = {"authorization", "proxy-authorization", "cookie", "x-api-token"}


def _default_resolver(host: str, port: int) -> Awaitable[list[str]]:
    return resolve_public_addresses(host, port)


def _safe_url_for_error(url: str) -> str:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if parsed.port and parsed.port != 443:
            host = f"{host}:{parsed.port}"
        return f"{parsed.scheme}://{host}{parsed.path}"
    except ValueError:
        return "<invalid-url>"


@dataclass(frozen=True)
class SafeResponse:
    status_code: int
    headers: httpx.Headers
    content: bytes
    url: str

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MalformedJSONError("Response body is not valid JSON") from exc

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise HTTPStatusError(
                f"Upstream returned HTTP {self.status_code}",
                status_code=self.status_code,
                url=_safe_url_for_error(self.url),
            )


@dataclass(frozen=True)
class _Redirect:
    location: str
    status_code: int


class _PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolve, validate, and connect to the validated IP in one step.

    Connecting to the exact validated IP (rather than resolving again inside the
    socket layer) prevents DNS-rebinding between validation and connection.
    """

    def __init__(
        self,
        resolver: RedirectResolver,
        backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._resolver = resolver
        self._backend = backend or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = validate_address_list(await self._resolver(host, port))
        last_error: Exception | None = None
        for address in addresses:
            try:
                return await self._backend.connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except SafeHTTPError:
                raise
            except Exception as exc:  # noqa: BLE001 - try next validated address
                last_error = exc
        if last_error is not None:
            raise NetworkError("Failed to connect to any validated address") from last_error
        raise BlockedAddressError("No validated public address available")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        raise BlockedAddressError("Unix sockets are not permitted for outbound requests")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


def _build_pinned_transport(resolver: RedirectResolver) -> httpx.AsyncHTTPTransport:
    ssl_context = httpx.create_ssl_context(verify=True, trust_env=False)
    pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl_context,
        max_connections=10,
        max_keepalive_connections=5,
        keepalive_expiry=5.0,
        http1=True,
        http2=False,
        retries=0,
        network_backend=_PinnedNetworkBackend(resolver),
    )
    transport = httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)
    # Replace httpx's default pool with our pinned, validated network backend.
    transport._pool = pool
    return transport


def parse_retry_after(value: str | None, *, max_wait: float) -> float | None:
    """Parse Retry-After seconds or HTTP-date, bounded by ``max_wait``."""
    if not value:
        return None
    raw = value.strip()
    try:
        if raw.isdigit():
            seconds = float(raw)
        else:
            parsed = parsedate_to_datetime(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            seconds = (parsed - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        return None
    return max(0.0, min(seconds, max_wait))


class SafeHTTPClient:
    """HTTPS-only outbound client with SSRF protection and bounded I/O."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        connect_timeout: float = 5.0,
        max_bytes: int = 1_000_000,
        max_redirects: int = 1,
        allow_redirects: bool = False,
        max_retries: int = 2,
        backoff_base: float = 0.25,
        max_backoff: float = 2.0,
        max_retry_after: float = 5.0,
        allowed_hosts: Sequence[str] | None = None,
        allowed_ports: Sequence[int] = (443,),
        user_agent: str = "opportunity-agent/0.1",
        resolver: RedirectResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: SleepFunc = asyncio.sleep,
    ) -> None:
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.allow_redirects = allow_redirects
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.max_backoff = max_backoff
        self.max_retry_after = max_retry_after
        self.allowed_hosts = tuple(allowed_hosts) if allowed_hosts is not None else None
        self.allowed_ports = tuple(allowed_ports)
        self.user_agent = user_agent
        raw_resolver: RedirectResolver = resolver or _default_resolver

        async def validated_resolver(host: str, port: int) -> list[str]:
            return validate_address_list(await raw_resolver(host, port))

        self._resolver: RedirectResolver = validated_resolver
        self._transport = transport
        self._sleep = sleep
        self._client: httpx.AsyncClient | None = None
        self._owns_client = False

    def _make_client(self) -> httpx.AsyncClient:
        transport = self._transport or _build_pinned_transport(self._resolver)
        return httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(self.timeout, connect=min(self.connect_timeout, self.timeout)),
            headers={"User-Agent": self.user_agent},
        )

    async def __aenter__(self) -> Self:
        self._client = self._make_client()
        self._owns_client = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
        self._client = None
        self._owns_client = False

    async def _run(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        content: bytes | None,
    ) -> SafeResponse:
        if self._client is not None:
            return await self._request_with(self._client, method, url, headers, content)
        async with self._make_client() as client:
            return await self._request_with(client, method, url, headers, content)

    async def _request_with(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        headers: dict[str, str] | None,
        content: bytes | None,
    ) -> SafeResponse:
        current_url = url
        current_method = method.upper()
        current_content = content
        current_headers = dict(headers or {})
        redirects = 0
        origin_host: str | None = None

        while True:
            validated = validate_outbound_url(
                current_url,
                allowed_hosts=self.allowed_hosts,
                allowed_ports=self.allowed_ports,
            )
            if origin_host is None:
                origin_host = validated.hostname
            # Preflight resolution for deterministic SSRF errors; the network
            # backend validates again right before connecting.
            await self._resolver(validated.hostname, validated.port)

            hop = await self._fetch_hop(
                client, current_method, current_url, current_headers, current_content
            )
            if isinstance(hop, SafeResponse):
                return hop

            if not self.allow_redirects:
                raise RedirectNotAllowedError(
                    "Redirects are not allowed for this request",
                    status_code=hop.status_code,
                    url=_safe_url_for_error(current_url),
                )
            redirects += 1
            if redirects > self.max_redirects:
                raise TooManyRedirectsError(
                    "Redirect limit exceeded",
                    status_code=hop.status_code,
                    url=_safe_url_for_error(current_url),
                )
            next_url = urljoin(current_url, hop.location)
            next_validated = validate_outbound_url(
                next_url,
                allowed_hosts=self.allowed_hosts,
                allowed_ports=self.allowed_ports,
            )
            if next_validated.hostname != origin_host:
                current_headers = {
                    k: v
                    for k, v in current_headers.items()
                    if k.lower() not in _SENSITIVE_HEADERS
                }
            if hop.status_code == 303 or (
                hop.status_code in {301, 302} and current_method in {"POST", "PUT", "PATCH"}
            ):
                current_method = "GET"
                current_content = None
            current_url = next_url

    async def _fetch_hop(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        headers: dict[str, str],
        content: bytes | None,
    ) -> SafeResponse | _Redirect:
        request = client.build_request(method, url, headers=headers, content=content)
        attempt = 0
        while True:
            retry_after: float | None = None
            try:
                response = await client.send(request, stream=True, follow_redirects=False)
            except httpx.TimeoutException as exc:
                if attempt < self.max_retries:
                    await self._backoff(attempt, None)
                    attempt += 1
                    continue
                raise RequestTimeoutError(
                    "Outbound request timed out", url=_safe_url_for_error(url)
                ) from exc
            except (httpx.ConnectError, httpx.ReadError, httpx.WriteError) as exc:
                if _contains_safe_error(exc):
                    raise
                if attempt < self.max_retries:
                    await self._backoff(attempt, None)
                    attempt += 1
                    continue
                raise NetworkError(
                    "Outbound network request failed", url=_safe_url_for_error(url)
                ) from exc

            try:
                status = response.status_code
                if status in _REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise MalformedResponseError(
                            "Redirect response is missing Location header",
                            status_code=status,
                            url=_safe_url_for_error(url),
                        )
                    return _Redirect(location=location, status_code=status)

                if status in _RETRY_STATUSES and attempt < self.max_retries:
                    retry_after = parse_retry_after(
                        response.headers.get("retry-after"), max_wait=self.max_retry_after
                    )
                else:
                    return await self._read_response(response, url)

                # Could not read a body here; close happens in finally below.
            finally:
                await response.aclose()

            await self._backoff(attempt, retry_after)
            attempt += 1

    async def _read_response(self, response: httpx.Response, url: str) -> SafeResponse:
        content_length = response.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_bytes:
                    raise ResponseTooLargeError(
                        "Response body exceeds configured size limit",
                        status_code=response.status_code,
                        url=_safe_url_for_error(url),
                    )
            except ValueError:
                pass
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > self.max_bytes:
                raise ResponseTooLargeError(
                    "Response body exceeds configured size limit",
                    status_code=response.status_code,
                    url=_safe_url_for_error(url),
                )
        return SafeResponse(
            status_code=response.status_code,
            headers=response.headers,
            content=bytes(body),
            url=url,
        )

    async def _backoff(self, attempt: int, retry_after: float | None) -> None:
        if retry_after is not None:
            delay = retry_after
        else:
            delay = min(self.backoff_base * (2**attempt), self.max_backoff)
        await self._sleep(delay)

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | str | None = None,
    ) -> SafeResponse:
        body: bytes | None
        if isinstance(content, str):
            body = content.encode("utf-8")
        else:
            body = content
        return await self._run(method, url, headers=headers, content=body)

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> SafeResponse:
        return await self._run("GET", url, headers=headers, content=None)

    async def post(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | str | None = None,
    ) -> SafeResponse:
        body = content.encode("utf-8") if isinstance(content, str) else content
        return await self._run("POST", url, headers=headers, content=body)

    async def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.json()


def _contains_safe_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, SafeHTTPError):
            return True
        current = current.__cause__ or current.__context__
    return False
