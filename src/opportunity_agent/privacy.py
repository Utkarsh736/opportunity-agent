"""Outbound privacy guard: fail-closed PII/protected-value detection."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .config import settings

EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
)
PHONE_RE = re.compile(
    r"""
    (?<!\d)
    (?:
        (?:\+\d{1,3}[\s.-]?)?
        (?:\(\d{2,5}\)|\d{2,5})
        (?:[\s.-]\d{2,5}){1,3}
        |
        \+?\d{10,15}
    )
    (?!\d)
    """,
    re.VERBOSE,
)
PROFILE_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:linkedin\.com|github\.com|gitlab\.com|twitter\.com|x\.com|"
    r"facebook\.com|instagram\.com|medium\.com|stackoverflow\.com)/[^\s\"'<>]+",
    re.IGNORECASE,
)

_PATTERN_CATEGORIES = {
    "protected_value": "configured protected value",
    "email": "email address",
    "phone": "phone number",
    "profile_url": "profile URL",
}


class PrivacyViolationError(Exception):
    """Raised when an outbound payload contains protected data.

    The message intentionally contains only matched categories, never the
    matched values or payload content.
    """

    code = "privacy_violation"

    def __init__(self, categories: Iterable[str]) -> None:
        self.categories = tuple(sorted(set(categories)))
        labels = ", ".join(_PATTERN_CATEGORIES.get(c, c) for c in self.categories)
        super().__init__(
            "Outbound payload blocked by privacy guard" + (f" (matched: {labels})" if labels else "")
        )


def _split_configured_values(raw: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;\n]", raw or "") if part.strip()]


def configured_protected_values(extra: Iterable[str] | None = None) -> list[str]:
    values: list[str] = []
    values.extend(_split_configured_values(settings.privacy_protected_values))
    for secret in (settings.llm_api_key, settings.api_token):
        if secret:
            values.append(secret)
    if extra:
        values.extend(value.strip() for value in extra if value and value.strip())
    deduped: list[str] = []
    for value in values:
        if value not in deduped:
            deduped.append(value)
    return deduped


def privacy_categories_in_text(
    text: str,
    *,
    protected_values: Iterable[str] | None = None,
    block_emails: bool | None = None,
    block_phones: bool | None = None,
    block_profile_urls: bool | None = None,
) -> set[str]:
    """Return categories present in text without returning the matched values."""
    categories: set[str] = set()
    values = configured_protected_values(protected_values)
    folded = text.casefold()
    for value in values:
        folded_value = value.strip().casefold()
        if folded_value and folded_value in folded:
            categories.add("protected_value")
            break
    check_emails = settings.privacy_block_emails if block_emails is None else block_emails
    check_phones = settings.privacy_block_phones if block_phones is None else block_phones
    check_profiles = (
        settings.privacy_block_profile_urls if block_profile_urls is None else block_profile_urls
    )
    if check_emails and EMAIL_RE.search(text):
        categories.add("email")
    if check_phones and PHONE_RE.search(text):
        categories.add("phone")
    if check_profiles and PROFILE_URL_RE.search(text):
        categories.add("profile_url")
    return categories


def serialize_for_outbound(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def guard_outbound_payload(
    payload: Any,
    *,
    protected_values: Iterable[str] | None = None,
    block_emails: bool | None = None,
    block_phones: bool | None = None,
    block_profile_urls: bool | None = None,
) -> bytes:
    """Serialize once, inspect the exact bytes, and fail closed on any match."""
    body = serialize_for_outbound(payload)
    # Decode exactly as it will be interpreted as JSON text.
    inspected = body.decode("utf-8")
    categories = privacy_categories_in_text(
        inspected,
        protected_values=protected_values,
        block_emails=block_emails,
        block_phones=block_phones,
        block_profile_urls=block_profile_urls,
    )
    if categories:
        raise PrivacyViolationError(categories)
    return body
