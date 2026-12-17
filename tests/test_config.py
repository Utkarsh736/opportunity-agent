import pytest
from pydantic import ValidationError

from opportunity_agent.config import Settings


def test_valid_settings_and_origin_list():
    settings = Settings(
        _env_file=None,
        app_env="production",
        database_url="sqlite:///./data/test.db",
        allowed_source_domains="Example.com, jobs.example.org",
        allowed_origins="http://localhost:3000, https://app.example.com",
        api_token="a-long-enough-token",
        llm_base_url="https://llm.example.com/v1",
    )
    assert settings.allowed_source_domains == "example.com,jobs.example.org"
    assert settings.origin_list() == ["http://localhost:3000", "https://app.example.com"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"app_env": "staging"},
        {"database_url": "postgresql://user:pass@localhost/db"},
        {"llm_provider": "unknown"},
        {"llm_base_url": "http://llm.example.com/v1"},
        {"llm_base_url": "https://user:pass@llm.example.com/v1"},
        {"request_timeout_seconds": 0},
        {"request_timeout_seconds": 500},
        {"max_description_chars": 0},
        {"max_response_bytes": 10},
        {"max_request_bytes": 10},
        {"http_max_retries": 9},
        {"min_match_score": 1.5},
        {"llm_max_tokens": 0},
        {"llm_max_explanations": 99},
        {"allowed_source_domains": "http://example.com"},
        {"allowed_source_domains": "*.example.com"},
        {"allowed_origins": "*"},
        {"allowed_origins": "null"},
        {"allowed_origins": "https://app.example.com/path"},
        {"api_token": "short"},
    ],
)
def test_invalid_settings_are_rejected(kwargs):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


def test_unknown_settings_keys_are_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, unexpected_setting="value")
