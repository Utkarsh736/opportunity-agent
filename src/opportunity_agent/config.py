from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$",
    re.IGNORECASE,
)
_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(?::\d{1,5})?$")


class Settings(BaseSettings):
    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./data/opportunities.db"
    llm_provider: Literal[
        "none", "groq", "gemini", "openrouter", "huggingface", "openai-compatible"
    ] = "none"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    request_timeout_seconds: int = Field(default=20, ge=1, le=120)
    max_description_chars: int = Field(default=12_000, ge=1, le=200_000)
    max_response_bytes: int = Field(default=2_000_000, ge=1024, le=50_000_000)
    max_request_bytes: int = Field(default=1_000_000, ge=1024, le=20_000_000)
    http_max_retries: int = Field(default=2, ge=0, le=5)
    min_match_score: float = Field(default=0.25, ge=0.0, le=1.0)
    allowed_source_domains: str = ""
    allowed_origins: str = ""
    api_token: str = ""
    llm_send_profile: bool = False
    llm_max_tokens: int = Field(default=300, ge=1, le=2000)
    llm_max_description_chars: int = Field(default=4000, ge=0, le=100_000)
    llm_max_explanations: int = Field(default=5, ge=0, le=10)
    privacy_protected_values: str = ""
    privacy_block_emails: bool = True
    privacy_block_phones: bool = True
    privacy_block_profile_urls: bool = True
    # Seconds between automatic discovery runs over the stored profile's
    # sources; 0 (default) disables the background loop.
    discovery_interval_seconds: int = Field(default=0, ge=0, le=604_800)
    model_config = SettingsConfigDict(env_file=".env", extra="forbid", case_sensitive=False)

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        if not value.startswith("sqlite:///"):
            raise ValueError("DATABASE_URL must use sqlite:/// in this release")
        return value

    @field_validator("llm_base_url")
    @classmethod
    def _validate_llm_base_url(cls, value: str) -> str:
        if not value:
            return value
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("LLM_BASE_URL must be an HTTPS URL without userinfo")
        return value

    @field_validator("allowed_source_domains")
    @classmethod
    def _validate_allowed_source_domains(cls, value: str) -> str:
        domains = [part.strip().lower() for part in value.split(",") if part.strip()]
        for domain in domains:
            if not _DOMAIN_RE.fullmatch(domain):
                raise ValueError("ALLOWED_SOURCE_DOMAINS must be a comma-separated list of domains")
        return ",".join(domains)

    @field_validator("allowed_origins")
    @classmethod
    def _validate_allowed_origins(cls, value: str) -> str:
        origins = [part.strip() for part in value.split(",") if part.strip()]
        if len(origins) > 20:
            raise ValueError("ALLOWED_ORIGINS supports at most 20 origins")
        for origin in origins:
            if origin == "*" or not _ORIGIN_RE.fullmatch(origin):
                raise ValueError(
                    "ALLOWED_ORIGINS must list explicit http(s) origins without wildcards"
                )
        return ",".join(origins)

    @field_validator("api_token")
    @classmethod
    def _validate_api_token(cls, value: str) -> str:
        if value and len(value) < 8:
            raise ValueError("API_TOKEN must be at least 8 characters when set")
        return value

    def origin_list(self) -> list[str]:
        return [part.strip() for part in self.allowed_origins.split(",") if part.strip()]


settings = Settings()
