import ipaddress

import pytest

from opportunity_agent.http.errors import (
    BlockedAddressError,
    BlockedHostError,
    InvalidURLError,
    NetworkError,
)
from opportunity_agent.http.providers import (
    PROVIDER_HOST_PATTERNS,
    ProviderInputError,
    greenhouse_url,
    lever_url,
    validate_provider_url,
    validate_slug,
)
from opportunity_agent.http.ssrf import (
    host_matches_patterns,
    is_disallowed_ip,
    resolve_and_validate,
    validate_address_list,
    validate_outbound_url,
)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",  # CGNAT
        "169.254.169.254",  # cloud metadata
        "0.0.0.0",
        "224.0.0.1",  # multicast
        "240.0.0.1",  # reserved
        "255.255.255.255",
        "192.0.2.10",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:10.0.0.1",
        "2001:db8::1",
    ],
)
def test_disallowed_addresses(address):
    assert is_disallowed_ip(address) is True


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111"])
def test_public_addresses_allowed(address):
    assert is_disallowed_ip(address) is False


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/",
        "ftp://example.com/",
        "https://user:pass@example.com/",
        "https://example.com:8443/",
        "https://example.com/\n",
        "https://example.com\\@evil.test/",
        "https://127.0.0.1/",
        "https://10.0.0.5/",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.64.0.1/",
        "https://[::ffff:127.0.0.1]/",
        "https://[::1]/",
        "https://0177.0.0.1/",
        "https://0x7f000001/",
        "https://2130706433/",
        "https://0x7f.0x00.0x00.0x01/",
        "https://localhost/",
        "https://app.localhost/",
        "https://service.internal/",
        "https://metadata.google.internal/",
        "https://instance-data/",
        "https://intranet/",
        "https://例子.测试/",
    ],
)
def test_rejects_unsafe_outbound_urls(url):
    with pytest.raises((InvalidURLError, BlockedAddressError, BlockedHostError)):
        validate_outbound_url(url)


def test_accepts_public_https_url():
    validated = validate_outbound_url("https://boards-api.greenhouse.io/v1/boards/acme/jobs")
    assert validated.hostname == "boards-api.greenhouse.io"
    assert validated.port == 443


def test_host_pattern_matching_exact_and_wildcard():
    assert host_matches_patterns("boards-api.greenhouse.io", ["boards-api.greenhouse.io"])
    assert host_matches_patterns("boards.greenhouse.io", ["*.greenhouse.io"])
    assert not host_matches_patterns("evilgreenhouse.io", ["*.greenhouse.io"])
    assert not host_matches_patterns("greenhouse.io.evil.test", ["*.greenhouse.io"])
    assert not host_matches_patterns("greenhouse.io", ["*.greenhouse.io"])
    assert not host_matches_patterns("boards-api.greenhouse.io", ["*"])
    assert not host_matches_patterns("evil.test", ["boards-api.greenhouse.io"])
    assert host_matches_patterns("anything.example.com", None)


def test_allowlist_rejects_unlisted_host():
    with pytest.raises(BlockedHostError):
        validate_outbound_url(
            "https://evil.test/jobs",
            allowed_hosts=PROVIDER_HOST_PATTERNS["greenhouse"],
        )


def test_resolve_and_validate_blocks_literal_private():
    with pytest.raises(BlockedAddressError):
        resolve_and_validate("127.0.0.1")
    with pytest.raises(BlockedAddressError):
        resolve_and_validate("::ffff:169.254.169.254")


def test_validate_address_list_rejects_mixed_public_private():
    with pytest.raises(BlockedAddressError):
        validate_address_list(["93.184.216.34", "10.0.0.1"])
    with pytest.raises(NetworkError):
        validate_address_list([])
    assert validate_address_list(["93.184.216.34", "93.184.216.34"]) == ["93.184.216.34"]


def test_resolve_and_validate_uses_dns(monkeypatch):
    import socket

    def fake_getaddrinfo(host, port, family=0, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert resolve_and_validate("example.com") == ["93.184.216.34"]

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.2", 443))],
    )
    with pytest.raises(BlockedAddressError):
        resolve_and_validate("example.com")


def test_resolve_and_validate_dns_failure(monkeypatch):
    import socket

    def fail(*args, **kwargs):
        raise socket.gaierror("no dns")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(NetworkError):
        resolve_and_validate("example.com")


def test_slug_validation_strict():
    for bad in ["", "../x", "a/b", "a.b", "a b", "a%2f", "-lead", "_lead", "a" * 65, "a\n", "a?x=1"]:
        with pytest.raises(ProviderInputError):
            validate_slug(bad)
    assert validate_slug("acme") == "acme"
    assert validate_slug("Acme_Co-2") == "Acme_Co-2"


def test_provider_urls_are_fixed_host():
    gh = greenhouse_url("acme")
    assert gh == "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
    lv = lever_url("acme")
    assert lv == "https://api.lever.co/v0/postings/acme?mode=json"
    assert validate_provider_url("greenhouse", gh)
    assert validate_provider_url("lever", lv)
    assert not validate_provider_url("greenhouse", "https://evil.test/v1/boards/acme/jobs")
    assert not validate_provider_url("lever", "https://api.lever.co.evil.test/v0/postings/acme")
    assert not validate_provider_url("lever", "http://api.lever.co/v0/postings/acme")
    assert not validate_provider_url("unknown", gh)


def test_ip_literal_helpers_smoke():
    # Sanity check that ipaddress parsing agrees with our disallow check.
    assert is_disallowed_ip(ipaddress.ip_address("169.254.169.254"))
