"""Provider framework: registry, contract, and normalized Job model."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .base import (
    FetchContext,
    FetchResult,
    Job,
    ListingIdentity,
    Provider,
    ProviderContext,
    ProviderEntry,
    ProviderParseError,
    SourceEntry,
    UnknownProviderError,
)
from .greenhouse import GreenhouseProvider
from .lever import LeverProvider
from .registry import ProviderRegistry

# Default application registry with built-in providers.
registry = ProviderRegistry()
registry.register(GreenhouseProvider())
registry.register(LeverProvider())


def register_provider(provider: Provider, *, replace: bool = False) -> None:
    registry.register(provider, replace=replace)


def get_provider(provider_id: str) -> Provider:
    return registry.get(provider_id)


def detect_provider(entry: SourceEntry | Mapping[str, Any]) -> Provider | None:
    return registry.detect(entry)


async def fetch_jobs(
    entry: SourceEntry | Mapping[str, Any],
    ctx: FetchContext | None = None,
) -> list[Job]:
    return await registry.fetch(entry, ctx)


__all__ = [
    "FetchContext",
    "FetchResult",
    "GreenhouseProvider",
    "Job",
    "LeverProvider",
    "ListingIdentity",
    "Provider",
    "ProviderContext",
    "ProviderEntry",
    "ProviderParseError",
    "ProviderRegistry",
    "SourceEntry",
    "UnknownProviderError",
    "detect_provider",
    "fetch_jobs",
    "get_provider",
    "register_provider",
    "registry",
]
