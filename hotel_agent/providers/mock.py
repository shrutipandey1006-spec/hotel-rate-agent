"""Deterministic demo provider: the same properties priced by several "sites".

The fixture holds *properties*, each with one offer per site, so the demo path
exercises the exact normalise -> cluster -> rank pipeline that live mode does.
"No demo data for that city" is a normal ProviderResult error, never an exception.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path

from hotel_agent.config import FIXTURES
from hotel_agent.models import HotelOffer, ProviderResult, SearchQuery
from hotel_agent.pricing import per_night_total

MOCK_SITES = ("goibibo", "makemytrip", "agoda", "booking")


def city_slug(location: str) -> str:
    return "".join(ch for ch in location.lower() if ch.isalnum())


def available_cities() -> list[str]:
    return sorted({p.stem.capitalize() for p in FIXTURES.glob("*.json")})


class MockProvider:
    def __init__(self, site: str, fixtures: Path | None = None) -> None:
        self.name = site
        self.fixtures = fixtures or FIXTURES

    async def search(self, query: SearchQuery) -> ProviderResult:
        started = time.perf_counter()
        path = self.fixtures / f"{city_slug(query.location)}.json"
        if not path.exists():
            return ProviderResult(
                provider=self.name,
                error=f"no demo data for {query.location!r} (try Goa, Manali or Jaipur)",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )

        payload = json.loads(path.read_text(encoding="utf-8"))
        offers: list[HotelOffer] = []
        for prop in payload.get("properties", []):
            offer = prop.get("offers", {}).get(self.name)
            if not offer:
                continue
            base = Decimal(str(offer["base"]))
            tax_pct = Decimal(str(offer.get("tax_pct", 18)))
            taxes = (base * query.nights * tax_pct / 100).quantize(Decimal("1"))
            per_night, total = per_night_total(base, taxes, query.nights)
            offers.append(
                HotelOffer(
                    provider=self.name,
                    name=prop["name"],
                    city=payload.get("city", query.location),
                    area=prop.get("area"),
                    stars=prop.get("stars"),
                    guest_rating=prop.get("rating"),
                    review_count=prop.get("reviews"),
                    price_per_night=per_night,
                    price_total=total,
                    taxes=taxes,
                    room_type=offer.get("room"),
                    meal_plan=offer.get("meal"),
                    free_cancellation=bool(offer.get("free_cancellation", False)),
                    property_type=prop.get("type", "hotel"),
                    url=offer["url"],
                    image=prop.get("image"),
                )
            )

        return ProviderResult(
            provider=self.name,
            offers=offers,
            latency_ms=int((time.perf_counter() - started) * 1000),
            raw_count=len(payload.get("properties", [])),
        )
