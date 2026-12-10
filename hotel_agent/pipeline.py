"""Public entry points used by the CLI, the API and the Streamlit UI."""

from __future__ import annotations

import asyncio

from hotel_agent.config import Settings, get_settings
from hotel_agent.graph import PhaseCallback, run_agent
from hotel_agent.models import ComparisonResult, SearchQuery
from hotel_agent.providers.base import HotelProvider
from hotel_agent.providers.registry import Mode


def compare(
    request: str | None = None,
    query: SearchQuery | None = None,
    settings: Settings | None = None,
    providers: list[HotelProvider] | None = None,
    mode: Mode | None = None,
    on_phase: PhaseCallback | None = None,
) -> ComparisonResult:
    """Blocking convenience wrapper (CLI, Streamlit, scripts)."""
    return asyncio.run(
        run_agent(
            request=request,
            query=query,
            settings=settings,
            providers=providers,
            mode=mode,
            on_phase=on_phase,
        )
    )


async def compare_async(
    request: str | None = None,
    query: SearchQuery | None = None,
    settings: Settings | None = None,
    providers: list[HotelProvider] | None = None,
    mode: Mode | None = None,
    on_phase: PhaseCallback | None = None,
) -> ComparisonResult:
    """Async entry point (FastAPI)."""
    return await run_agent(
        request=request,
        query=query,
        settings=settings,
        providers=providers,
        mode=mode,
        on_phase=on_phase,
    )


__all__ = ["compare", "compare_async", "get_settings"]
