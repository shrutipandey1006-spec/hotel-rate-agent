"""Phase 3 - cluster: recognise the same property across sites and price it."""

from __future__ import annotations

import re
from decimal import Decimal

from rapidfuzz import fuzz

from hotel_agent.config import Settings
from hotel_agent.models import Cluster, HotelOffer

_GENERIC = {"hotel", "hotels", "the", "by", "and", "resort", "spa", "goa", "stay", "inn", "house", "a", "of"}


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", name.lower())
    tokens = [t for t in cleaned.split() if t not in _GENERIC]
    return " ".join(tokens)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize_name(name)).strip("-")


def same_property(a: str, b: str, threshold: int) -> bool:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return False
    return fuzz.token_set_ratio(na, nb) >= threshold


def run_cluster(offers: list[HotelOffer], settings: Settings) -> list[Cluster]:
    clusters: list[Cluster] = []
    for offer in sorted(offers, key=lambda o: o.price_per_night):
        match = next(
            (
                c
                for c in clusters
                if c.city.lower() == offer.city.lower()
                and same_property(c.name, offer.name, settings.cluster_threshold)
            ),
            None,
        )
        if match is None:
            clusters.append(
                Cluster(
                    key=_slug(offer.name),
                    name=offer.name,
                    city=offer.city,
                    area=offer.area,
                    stars=offer.stars,
                    guest_rating=offer.guest_rating,
                    review_count=offer.review_count,
                    property_type=offer.property_type,
                    best=offer,
                    offers=[offer],
                    image=offer.image,
                )
            )
        else:
            match.offers.append(offer)

    for cluster in clusters:
        _finalise(cluster)
    return clusters


def _finalise(cluster: Cluster) -> None:
    cheapest = min(cluster.offers, key=lambda o: o.price_per_night)
    priciest = max(cluster.offers, key=lambda o: o.price_per_night)
    cluster.best = cheapest
    cluster.sites = sorted({o.provider for o in cluster.offers})
    cluster.price_spread = (priciest.price_per_night - cheapest.price_per_night).quantize(Decimal("1"))
    # Prefer the most-reviewed / best-rated metadata available across sites.
    rated = [o for o in cluster.offers if o.guest_rating is not None]
    if rated:
        cluster.guest_rating = max(o.guest_rating for o in rated if o.guest_rating is not None)
    reviewed = [o for o in cluster.offers if o.review_count]
    if reviewed:
        cluster.review_count = max(o.review_count for o in reviewed if o.review_count)
    cluster.image = next((o.image for o in cluster.offers if o.image), cluster.image)
    cluster.area = cluster.area or next((o.area for o in cluster.offers if o.area), None)
    cluster.stars = cluster.stars or next((o.stars for o in cluster.offers if o.stars), None)
    cluster.property_type = cheapest.property_type
