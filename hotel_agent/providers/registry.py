"""Provider registry: mock mode fans out over simulated sites, live mode searches.

Live mode defaults to Gemini + Google Search (no browser, no scraping). The
Playwright/Goibibo adapter stays available for `LIVE_PROVIDER=goibibo`.
"""

from __future__ import annotations

from typing import Literal

from hotel_agent.config import Settings
from hotel_agent.providers.base import HotelProvider
from hotel_agent.providers.gemini_search import GeminiSearchProvider
from hotel_agent.providers.goibibo import GoibiboProvider
from hotel_agent.providers.mock import MOCK_SITES, MockProvider

Mode = Literal["mock", "live"]


def build_providers(settings: Settings, mode: Mode | None = None) -> list[HotelProvider]:
    chosen = mode or settings.hotel_agent_mode
    if chosen == "live":
        if settings.live_provider == "goibibo":
            return [GoibiboProvider(settings)]
        return [GeminiSearchProvider(settings)]
    return [MockProvider(site) for site in MOCK_SITES]
