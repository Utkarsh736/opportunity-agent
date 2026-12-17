"""Structured error types for the safe outbound HTTP client."""

from __future__ import annotations


class SafeHTTPError(Exception):
    """Base error with a stable machine-readable code and no secret payload."""

    code = "safe_http_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or type(self).code
        self.status_code = status_code
        self.url = url


class InvalidURLError(SafeHTTPError):
    code = "invalid_url"


class BlockedHostError(SafeHTTPError):
    code = "blocked_host"


class BlockedAddressError(SafeHTTPError):
    code = "blocked_address"


class RedirectNotAllowedError(SafeHTTPError):
    code = "redirect_not_allowed"


class TooManyRedirectsError(SafeHTTPError):
    code = "too_many_redirects"


class ResponseTooLargeError(SafeHTTPError):
    code = "response_too_large"


class HTTPStatusError(SafeHTTPError):
    code = "http_status"


class RequestTimeoutError(SafeHTTPError):
    code = "timeout"


class NetworkError(SafeHTTPError):
    code = "network_error"


class MalformedResponseError(SafeHTTPError):
    code = "malformed_response"


class MalformedJSONError(MalformedResponseError):
    code = "malformed_json"
