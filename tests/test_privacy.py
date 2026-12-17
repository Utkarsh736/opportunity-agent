import json

import pytest

from opportunity_agent.config import settings
from opportunity_agent.privacy import (
    PrivacyViolationError,
    guard_outbound_payload,
    privacy_categories_in_text,
)


@pytest.fixture(autouse=True)
def _clean_privacy_settings(monkeypatch):
    monkeypatch.setattr(settings, "privacy_protected_values", "")
    monkeypatch.setattr(settings, "privacy_block_emails", True)
    monkeypatch.setattr(settings, "privacy_block_phones", True)
    monkeypatch.setattr(settings, "privacy_block_profile_urls", True)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "api_token", "")


def test_blocks_configured_protected_value_without_echoing_it(monkeypatch):
    monkeypatch.setattr(settings, "privacy_protected_values", "Jane Secret, ProjectX")
    payload = {"profile": {"name": "jane secret", "note": "Hello projectx"}}
    with pytest.raises(PrivacyViolationError) as exc_info:
        guard_outbound_payload(payload)
    message = str(exc_info.value)
    assert "protected_value" in exc_info.value.categories
    assert "Jane Secret" not in message
    assert "jane secret" not in message
    assert "ProjectX" not in message


def test_blocks_email_phone_and_profile_url_patterns():
    cases = [
        ("email", "contact alice@example.com for details"),
        ("phone", "call +91 98765 43210 now"),
        ("phone", "telephone 9876543210"),
        ("profile_url", "see https://www.linkedin.com/in/jane-doe"),
        ("profile_url", "code at https://github.com/jane/repo"),
    ]
    for expected, text in cases:
        categories = privacy_categories_in_text(text)
        assert expected in categories
        with pytest.raises(PrivacyViolationError) as exc_info:
            guard_outbound_payload({"text": text})
        assert expected in exc_info.value.categories
        assert text not in str(exc_info.value)


def test_optional_patterns_can_be_disabled(monkeypatch):
    text = "alice@example.com +91 98765 43210 https://github.com/jane"
    monkeypatch.setattr(settings, "privacy_block_emails", False)
    monkeypatch.setattr(settings, "privacy_block_phones", False)
    monkeypatch.setattr(settings, "privacy_block_profile_urls", False)
    assert privacy_categories_in_text(text) == set()
    body = guard_outbound_payload({"text": text})
    assert json.loads(body)["text"] == text


def test_blocks_api_key_if_it_ever_appears_in_payload(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "sk-live-supersecret")
    with pytest.raises(PrivacyViolationError) as exc_info:
        guard_outbound_payload({"nested": {"value": "prefix sk-live-supersecret suffix"}})
    assert "protected_value" in exc_info.value.categories
    assert "sk-live-supersecret" not in str(exc_info.value)


def test_clean_payload_returns_exact_serialized_bytes():
    payload = {"b": 1, "a": {"text": "normal job description"}}
    body = guard_outbound_payload(payload)
    assert isinstance(body, bytes)
    assert json.loads(body) == payload


def test_phone_pattern_does_not_flag_scores_or_short_numbers():
    assert privacy_categories_in_text('{"score": 0.9123, "id": 1234, "year": 2026}') == set()
