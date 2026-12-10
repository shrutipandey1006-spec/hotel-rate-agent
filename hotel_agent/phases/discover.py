"""Phase 1 - discover: fan out over all providers concurrently.

Partial failure is a first-class outcome: a site that is slow, blocked or down
becomes a ProviderResult.error, and the other sites still produce a top 5.
"""

from __future__ import annotations

import asyncio
import time

from hotel_agent.config import Settings
from hotel_agent.models import ProviderResult, SearchQuery
from hotel_agent.providers.base import HotelProvider


async def run_discover(
    query: SearchQuery, providers: list[HotelProvider], settings: Settings
) -> list[ProviderResult]:
    timeout = 20.0 if settings.hotel_agent_mode == "mock" else settings.browser_timeout_ms / 1000 + 15

    async def safe(provider: HotelProvider) -> ProviderResult:
        started = time.perf_counter()
        try:
            return await asyncio.wait_for(provider.search(query), timeout=timeout)
        except TimeoutError:
            return _failed(provider.name, f"timed out after {timeout:.0f}s", started)
        except Exception as exc:  # noqa: BLE001 - never let one site break the run
            return _failed(provider.name, f"{type(exc).__name__}: {exc}", started)

    return list(await asyncio.gather(*(safe(p) for p in providers)))


def _failed(name: str, error: str, started: float) -> ProviderResult:
    return ProviderResult(
        provider=name, error=error, latency_ms=int((time.perf_counter() - started) * 1000)
    )
