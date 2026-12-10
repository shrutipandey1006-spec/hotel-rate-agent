from __future__ import annotations

from datetime import date, timedelta

import pytest

from hotel_agent.config import Settings, get_settings
from hotel_agent.models import SearchQuery
from hotel_agent.providers.goibibo import GoibiboProvider

pytestmark = pytest.mark.live


@pytest.fixture
def live_settings() -> Settings:
    settings = get_settings()
    if not settings.goibibo_live:
        pytest.skip("GOIBIBO_LIVE is not enabled (this marker is for the nightly job)")
    return settings.model_copy(update={"hotel_agent_mode": "live"})


async def test_live_goibibo_returns_real_offers(live_settings: Settings):
    query = SearchQuery(
        location="Goa",
        checkin=date.today() + timedelta(days=21),
        checkout=date.today() + timedelta(days=24),
        adults=2,
    )
    result = await GoibiboProvider(live_settings).search(query)

    if result.error and result.error.startswith(("blocked", "network")):
        pytest.skip(f"Goibibo unreachable from this network: {result.error}")

    assert result.error is None, result.error
    assert result.raw_count >= 10, f"only {result.raw_count} raw records"
    assert result.offers, "parser returned no offers"
    assert all(o.price_per_night > 0 and o.url.startswith("http") for o in result.offers)
    assert result.latency_ms < 90_000
