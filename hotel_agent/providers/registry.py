"""Provider registry: mock mode fans out over simulated sites, live mode scrapes."""

from __future__ import annotations

from typing import Literal

from hotel_agent.config import Settings
from hotel_agent.providers.base import HotelProvider
from hotel_agent.providers.goibibo import GoibiboProvider
from hotel_agent.providers.mock import MOCK_SITES, MockProvider

Mode = Literal["mock", "live"]


def build_providers(settings: Settings, mode: Mode | None = None) -> list[HotelProvider]:
    chosen = mode or settings.hotel_agent_mode
    if chosen == "live":
        return [GoibiboProvider(settings)]
    return [MockProvider(site) for site in MOCK_SITES]
