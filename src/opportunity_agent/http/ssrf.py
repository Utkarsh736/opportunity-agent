"""SSRF defenses: URL validation, DNS resolution, and public-address checks."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from .errors import BlockedAddressError, BlockedHostError, InvalidURLError, NetworkError

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# Networks that must never be contacted even if a Python version reports them
# as globally routable (or misses a special-use range).
_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # link-local / cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("::ffff:0:0/96"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("2001::/32"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)

_BLOCKED_HOST_SUFFIXES = (
    "localhost",
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
    ".localhost.localdomain",
)
_BLOCKED_HOSTS = {
    "metadata.google.internal",
    "metadata",
    "instance-data",
    "instance-data.ec2.internal",
}

# Numeric-looking labels: decimal, hex (0x..) or octal-ish (leading zero).
_NUMERIC_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)$", re.IGNORECASE)
_HOSTNAME_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HOSTNAME_RE = re.compile(r"^[a-z0-9.-]{1,253}$")

Resolver = Callable[[str, int], Awaitable[list[str]]]


@dataclass(frozen=True)
class ValidatedURL:
    url: str
    scheme: str
    hostname: str
    port: int


def _unwrap_ip(ip: IPAddress) -> IPAddress:
    """Unwrap IPv4-mapped / 6to4 / Teredo addresses before validation."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip.sixtofour is not None:
            return ip.sixtofour
        if ip.teredo is not None:
            return ip.teredo[0]
    return ip


def is_disallowed_ip(ip: IPAddress | str) -> bool:
    """Return True when an address is loopback/private/reserved/etc."""
    parsed = ipaddress.ip_address(ip) if isinstance(ip, str) else ip
    candidate = _unwrap_ip(parsed)
    if (
        candidate.is_loopback
        or candidate.is_private
        or candidate.is_link_local
        or candidate.is_multicast
        or candidate.is_reserved
        or candidate.is_unspecified
        or getattr(candidate, "is_site_local", False)
        or not candidate.is_global
    ):
        return True
    for network in _BLOCKED_NETWORKS:
        if candidate.version == network.version and candidate in network:
            return True
    return False


def host_matches_patterns(hostname: str, patterns: Sequence[str] | None) -> bool:
    """Match a hostname against exact or ``*.example.com`` allowlist patterns."""
    if patterns is None:
        return True
    host = hostname.lower().rstrip(".")
    for raw in patterns:
        pattern = raw.strip().lower().rstrip(".")
        if not pattern or pattern == "*":
            continue
        if pattern.startswith("*."):
            suffix = pattern[1:]  # ".example.com"
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == pattern:
            return True
    return False


def _validate_hostname(hostname: str) -> None:
    if not hostname:
        raise InvalidURLError("URL must include a hostname")
    if hostname != hostname.strip() or any(ch.isspace() for ch in hostname):
        raise InvalidURLError("URL hostname contains whitespace")
    if not hostname.isascii():
        raise InvalidURLError("Internationalized hostnames are not permitted")
    host = hostname.lower().rstrip(".")
    if not host or host.startswith(".") or host.endswith(".") or ".." in host:
        raise InvalidURLError("URL hostname is malformed")
    if host in _BLOCKED_HOSTS or any(host == s.lstrip(".") or host.endswith(s) for s in _BLOCKED_HOST_SUFFIXES):
        raise BlockedHostError("Hostname is not a permitted public host")

    # Direct IP literals (including IPv6 such as ::1 or ::ffff:127.0.0.1).
    literal = _parse_address(host)
    if literal is not None:
        if is_disallowed_ip(literal):
            raise BlockedAddressError("IP literal is not publicly routable")
        return

    # A host made solely of numeric-ish labels can be an alternate IPv4 literal
    # (decimal, hex, octal, shortened forms). Reject anything ambiguous.
    labels = host.split(".")
    if all(_NUMERIC_LABEL_RE.match(label) for label in labels):
        raise InvalidURLError("Ambiguous numeric IP literal is not permitted")
    if any(label.startswith("0x") for label in labels):
        raise InvalidURLError("Hex IP literals are not permitted")

    # Single-label hosts are almost always internal names.
    if "." not in host:
        raise BlockedHostError("Single-label hostnames are not permitted")
    if not _HOSTNAME_RE.match(host):
        raise InvalidURLError("URL hostname contains invalid characters")
    for label in labels:
        if not _HOSTNAME_LABEL_RE.match(label):
            raise InvalidURLError("URL hostname label is invalid")


def validate_outbound_url(
    url: str,
    *,
    allowed_hosts: Sequence[str] | None = None,
    allowed_ports: Sequence[int] = (443,),
) -> ValidatedURL:
    """Validate URL syntax, scheme, host, port, and literal IP safety."""
    if not isinstance(url, str) or not url:
        raise InvalidURLError("URL must be a non-empty string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url) or "\\" in url:
        raise InvalidURLError("URL contains control or backslash characters")
    if " " in url:
        raise InvalidURLError("URL contains whitespace")
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise InvalidURLError("Only HTTPS outbound requests are permitted")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidURLError("URL userinfo is not permitted")
    try:
        hostname = parsed.hostname
        port = parsed.port or 443
    except ValueError as exc:
        raise InvalidURLError("URL has an invalid host or port") from exc
    if hostname is None:
        raise InvalidURLError("URL must include a hostname")
    _validate_hostname(hostname)
    if port not in allowed_ports:
        raise InvalidURLError("URL port is not permitted")
    if not host_matches_patterns(hostname, allowed_hosts):
        raise BlockedHostError("Hostname is not on the provider allowlist")
    return ValidatedURL(url=url, scheme="https", hostname=hostname.lower().rstrip("."), port=port)


def _parse_address(value: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None


def validate_address_list(addresses: Sequence[str]) -> list[str]:
    """Validate a resolver's answer: every address must be publicly routable."""
    validated: list[str] = []
    for raw in addresses:
        ip = _parse_address(raw)
        if ip is None or is_disallowed_ip(ip):
            raise BlockedAddressError("Resolved host includes a non-public address")
        text = str(ip)
        if text not in validated:
            validated.append(text)
    if not validated:
        raise NetworkError("DNS resolution returned no addresses")
    return validated


def resolve_and_validate(host: str, port: int = 443, *, family: int = 0) -> list[str]:
    """Resolve a hostname and ensure every returned address is public."""
    literal = _parse_address(host)
    if literal is not None:
        if is_disallowed_ip(literal):
            raise BlockedAddressError("IP literal is not publicly routable")
        return [str(literal)]
    hostname = host.lower().rstrip(".")
    _validate_hostname(hostname)
    try:
        infos = socket.getaddrinfo(hostname, port, family=family, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise NetworkError("DNS resolution failed") from exc
    return validate_address_list([str(info[4][0]) for info in infos])


async def resolve_public_addresses(
    host: str,
    port: int = 443,
    *,
    resolver: Callable[[str, int], list[str]] | None = None,
) -> list[str]:
    """Async wrapper around :func:`resolve_and_validate` (offloaded to a thread)."""
    if resolver is None:
        return await asyncio.to_thread(resolve_and_validate, host, port)
    if _parse_address(host) is not None:
        return resolve_and_validate(host, port)
    addresses = await asyncio.to_thread(resolver, host, port)
    return validate_address_list(addresses)
