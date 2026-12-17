"""Provider-specific URL construction and allowlists."""

from __future__ import annotations

import re

from .errors import SafeHTTPError
from .ssrf import host_matches_patterns, validate_outbound_url

# Exact fixed API hosts allowed per provider (wildcard patterns are supported by
# host_matches_patterns for future providers, but current providers stay pinned).
PROVIDER_HOST_PATTERNS: dict[str, tuple[str, ...]] = {
    "greenhouse": ("boards-api.greenhouse.io",),
    "lever": ("api.lever.co",),
}

_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class ProviderInputError(SafeHTTPError, ValueError):
    code = "invalid_provider_input"


def validate_slug(slug: str, *, field: str = "slug") -> str:
    """Accept only short, path-safe provider tokens/slugs."""
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
        raise ProviderInputError(
            f"Invalid {field}: use 1-64 characters of letters, digits, hyphen, or underscore"
        )
    return slug


def _validated_provider_url(provider: str, url: str) -> str:
    patterns = PROVIDER_HOST_PATTERNS.get(provider)
    if not patterns:
        raise ProviderInputError("Unsupported provider")
    validated = validate_outbound_url(url, allowed_hosts=patterns, allowed_ports=(443,))
    return validated.url


def greenhouse_url(board_token: str) -> str:
    token = validate_slug(board_token, field="board token")
    return _validated_provider_url(
        "greenhouse",
        f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true",
    )


def lever_url(company_slug: str) -> str:
    slug = validate_slug(company_slug, field="company slug")
    return _validated_provider_url(
        "lever",
        f"https://api.lever.co/v0/postings/{slug}?mode=json",
    )


def validate_provider_url(provider: str, url: str) -> bool:
    """Check that a URL belongs to the fixed host allowlist for a provider."""
    patterns = PROVIDER_HOST_PATTERNS.get(provider)
    if not patterns:
        return False
    try:
        validated = validate_outbound_url(url, allowed_hosts=patterns, allowed_ports=(443,))
    except SafeHTTPError:
        return False
    return host_matches_patterns(validated.hostname, patterns)
