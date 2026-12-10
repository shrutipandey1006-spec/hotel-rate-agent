from __future__ import annotations

from datetime import date

import pytest

from hotel_agent.config import RankWeights, Settings
from hotel_agent.models import HotelOffer, SearchQuery


@pytest.fixture
def settings() -> Settings:
    return Settings(
        gemini_api_key="",
        hotel_agent_mode="mock",
        weights=RankWeights(),
        _env_file=None,
    )


@pytest.fixture
def goa_query() -> SearchQuery:
    return SearchQuery(
        location="Goa",
        checkin=date(2026, 12, 20),
        checkout=date(2026, 12, 23),
        adults=2,
    )


def offer(
    name: str,
    provider: str,
    price: int,
    *,
    city: str = "Goa",
    stars: float = 3,
    rating: float = 4.0,
    reviews: int = 100,
    area: str = "Candolim",
    property_type: str = "hotel",
    free_cancellation: bool = True,
    meal: str = "Breakfast included",
) -> HotelOffer:
    return HotelOffer(
        provider=provider,
        name=name,
        city=city,
        area=area,
        stars=stars,
        guest_rating=rating,
        review_count=reviews,
        price_per_night=price,
        price_total=price * 3,
        taxes=0,
        room_type="Deluxe",
        meal_plan=meal,
        free_cancellation=free_cancellation,
        property_type=property_type,  # type: ignore[arg-type]
        url=f"https://example.com/{provider}/{name.replace(' ', '-').lower()}",
    )
