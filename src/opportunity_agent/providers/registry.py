"""Provider registry with id lookup and optional entry detection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .base import (
    FetchContext,
    FetchResult,
    Job,
    Provider,
    SourceEntry,
    UnknownProviderError,
    coerce_entry,
)


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, Provider] = {}

    def register(self, provider: Provider, *, replace: bool = False) -> None:
        provider_id = provider.id.strip().lower()
        if not provider_id:
            raise ValueError("Provider id must be non-empty")
        if provider_id in self._providers and not replace:
            raise ValueError(f"Provider '{provider_id}' is already registered")
        self._providers[provider_id] = provider

    def get(self, provider_id: str) -> Provider:
        key = (provider_id or "").strip().lower()
        provider = self._providers.get(key)
        if provider is None:
            registered = ", ".join(sorted(self._providers)) or "none"
            raise UnknownProviderError(
                f"Unsupported provider '{provider_id}'; registered providers: {registered}"
            )
        return provider

    def detect(self, entry: SourceEntry | Mapping[str, Any]) -> Provider | None:
        try:
            normalized = coerce_entry(entry)
        except Exception:  # noqa: BLE001 - malformed entries cannot be detected
            return None
        if normalized.provider:
            provider = self._providers.get(normalized.provider.lower())
            if provider is not None and provider.detect(normalized):
                return provider
            return None
        for provider in self._providers.values():
            if self._matches(provider, normalized):
                return provider
        return None

    @staticmethod
    def _matches(provider: Provider, entry: SourceEntry) -> bool:
        try:
            return provider.detect(entry)
        except Exception:  # noqa: BLE001 - a broken detector must not break detection
            return False

    def resolve(self, entry: SourceEntry | Mapping[str, Any]) -> Provider:
        normalized = coerce_entry(entry)
        if normalized.provider:
            return self.get(normalized.provider)
        detected = self.detect(normalized)
        if detected is None:
            raise UnknownProviderError("Unable to detect provider for source entry")
        return detected

    def ids(self) -> list[str]:
        return sorted(self._providers)

    async def fetch(
        self,
        entry: SourceEntry | Mapping[str, Any],
        ctx: FetchContext | None = None,
    ) -> list[Job]:
        normalized = coerce_entry(entry)
        provider = self.resolve(normalized)
        return await provider.fetch(normalized, ctx or FetchContext())

    async def fetch_snapshot(
        self,
        entry: SourceEntry | Mapping[str, Any],
        ctx: FetchContext | None = None,
    ) -> FetchResult:
        normalized = coerce_entry(entry)
        provider = self.resolve(normalized)
        return await provider.fetch_snapshot(normalized, ctx or FetchContext())
