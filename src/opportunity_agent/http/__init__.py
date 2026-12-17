"""Safe outbound HTTP primitives.

All server-side outbound requests must go through :class:`SafeHTTPClient`.
"""

from .client import SafeHTTPClient, SafeResponse
from .errors import (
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
    SafeHTTPError,
    TooManyRedirectsError,
)
from .providers import (
    PROVIDER_HOST_PATTERNS,
    ProviderInputError,
    greenhouse_url,
    lever_url,
    validate_provider_url,
    validate_slug,
)
from .ssrf import (
    host_matches_patterns,
    is_disallowed_ip,
    resolve_and_validate,
    validate_outbound_url,
)

__all__ = [
    "PROVIDER_HOST_PATTERNS",
    "BlockedAddressError",
    "BlockedHostError",
    "HTTPStatusError",
    "InvalidURLError",
    "MalformedJSONError",
    "MalformedResponseError",
    "NetworkError",
    "ProviderInputError",
    "RedirectNotAllowedError",
    "RequestTimeoutError",
    "ResponseTooLargeError",
    "SafeHTTPClient",
    "SafeHTTPError",
    "SafeResponse",
    "TooManyRedirectsError",
    "greenhouse_url",
    "host_matches_patterns",
    "is_disallowed_ip",
    "lever_url",
    "resolve_and_validate",
    "validate_outbound_url",
    "validate_provider_url",
    "validate_slug",
]
