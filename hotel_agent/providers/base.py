"""Provider interface. A new website = one new class implementing this protocol."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from hotel_agent.models import ProviderResult, SearchQuery


class ProviderError(RuntimeError):
    """Raised when a site cannot be searched (network, parse, challenge page)."""


class BlockedError(ProviderError):
    """The site served a bot/captcha challenge. We report it; we do not fight it."""


@runtime_checkable
class HotelProvider(Protocol):
    name: str

    async def search(self, query: SearchQuery) -> ProviderResult: ...
