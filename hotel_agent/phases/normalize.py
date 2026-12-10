"""Phase 2 - normalise: one comparable shape for every offer.

- property type / budget / rating filters
- sanity range and per-city outlier trim (bad scrapes, wrong currency, per-person prices)
"""

from __future__ import annotations

from decimal import Decimal
from statistics import median

from hotel_agent.models import HotelOffer, SearchQuery

MIN_PER_NIGHT = Decimal(500)
MAX_PER_NIGHT = Decimal(200_000)


def run_normalize(offers: list[HotelOffer], query: SearchQuery) -> tuple[list[HotelOffer], list[str]]:
    notes: list[str] = []

    def keeps(offer: HotelOffer) -> bool:
        if offer.currency != "INR":
            return False
        if offer.property_type not in query.property_types:
            return False
        if not (MIN_PER_NIGHT <= offer.price_per_night <= MAX_PER_NIGHT):
            return False
        if query.max_price_per_night and offer.price_per_night > query.max_price_per_night:
            return False
        if query.min_rating and (offer.guest_rating or 0) < query.min_rating:
            return False
        if query.area and (offer.area or "").lower() != query.area.lower():
            return False
        return True

    kept = [o for o in offers if keeps(o)]
    if not kept:
        return [], notes

    city_median = Decimal(median([o.price_per_night for o in kept]))
    floor, ceiling = city_median / 3, city_median * 3
    trimmed = [o for o in kept if floor <= o.price_per_night <= ceiling]
    if len(trimmed) < len(kept):
        notes.append(f"Trimmed {len(kept) - len(trimmed)} outlier prices (>3x the city median).")

    # Identical offer repeated by the same site: keep it once.
    seen: set[tuple[str, str, str]] = set()
    unique: list[HotelOffer] = []
    for offer in trimmed:
        key = (offer.provider, offer.name.lower(), str(offer.price_per_night))
        if key in seen:
            continue
        seen.add(key)
        unique.append(offer)
    return unique, notes
