"""Phase 4 - rank: weighted score + diversity guard -> the shortlist."""

from __future__ import annotations

import math
from decimal import Decimal

from hotel_agent.config import Settings
from hotel_agent.models import Cluster, RankedOffer
from hotel_agent.pricing import inr


def _price_score(price: Decimal, lo: Decimal, hi: Decimal) -> float:
    if hi <= lo:
        return 1.0
    return max(0.0, min(1.0, 1.0 - float((price - lo) / (hi - lo))))


def _flexibility(cluster: Cluster) -> float:
    best = cluster.best
    has_breakfast = "breakfast" in (best.meal_plan or "").lower()
    return 0.5 * float(best.free_cancellation) + 0.5 * float(has_breakfast)


def _deal(cluster: Cluster) -> float:
    if cluster.price_spread <= 0:
        return 0.0
    priciest = max(o.price_per_night for o in cluster.offers)
    return max(0.0, min(1.0, float(cluster.price_spread / priciest)))


def _bucket(cluster: Cluster) -> str:
    stars = cluster.stars or (cluster.guest_rating or 3)
    if stars <= 2.5:
        return "budget"
    if stars < 4:
        return "3-star"
    if stars < 4.5:
        return "4-star"
    return "5-star"


def _reasons(rank: int, cluster: Cluster, price_rank: int, total: int) -> list[str]:
    best = cluster.best
    reasons: list[str] = []
    if price_rank == 1:
        reasons.append("Lowest tax-inclusive price in the shortlist")
    elif cluster.price_spread > 0:
        reasons.append(
            f"Rs {inr(cluster.price_spread)}/night cheaper on {best.provider.title()} "
            f"than the priciest site checked"
        )
    if cluster.guest_rating:
        reviews = f" from {cluster.review_count:,} reviews" if cluster.review_count else ""
        reasons.append(f"Rated {cluster.guest_rating:g}/5{reviews}")
    if cluster.stars:
        reasons.append(f"{cluster.stars:g}-star {cluster.property_type}")
    if best.free_cancellation:
        reasons.append("Free cancellation")
    if "breakfast" in (best.meal_plan or "").lower():
        reasons.append("Breakfast included")
    if cluster.area:
        reasons.append(f"Located in {cluster.area}")
    return reasons[:4]


def run_rank(clusters: list[Cluster], settings: Settings, sort: str = "best") -> list[RankedOffer]:
    if not clusters:
        return []

    prices = [c.best.price_per_night for c in clusters]
    lo, hi = min(prices), max(prices)
    review_max = max((c.review_count or 0) for c in clusters) or 0
    weights = settings.weights

    scored: list[RankedOffer] = []
    for cluster in clusters:
        price_score = _price_score(cluster.best.price_per_night, lo, hi)
        quality_score = (cluster.guest_rating or 3.0) / 5.0
        review_score = (
            math.log1p(cluster.review_count or 0) / math.log1p(review_max) if review_max else 0.0
        )
        location_score = 0.5
        flexibility_score = _flexibility(cluster)
        deal_score = _deal(cluster)

        score = (
            weights.price * price_score
            + weights.quality * quality_score
            + weights.reviews * review_score
            + weights.location * location_score
            + weights.flexibility * flexibility_score
            + weights.deal * deal_score
        )
        scored.append(
            RankedOffer(
                rank=0,
                cluster=cluster,
                score=round(score, 4),
                price_score=round(price_score, 4),
                quality_score=round(quality_score, 4),
                review_score=round(review_score, 4),
                location_score=round(location_score, 4),
                flexibility_score=round(flexibility_score, 4),
                deal_score=round(deal_score, 4),
            )
        )

    if sort == "cheapest":
        scored.sort(key=lambda r: (r.cluster.best.price_per_night, -r.score))
    elif sort == "rating":
        scored.sort(key=lambda r: (-(r.cluster.guest_rating or 0), r.cluster.best.price_per_night))
    else:
        scored.sort(key=lambda r: (-r.score, r.cluster.best.price_per_night))

    shortlist: list[RankedOffer] = []
    buckets: dict[str, int] = {}
    use_diversity = sort == "best"
    for ranked in scored:
        bucket = _bucket(ranked.cluster)
        if use_diversity and buckets.get(bucket, 0) >= settings.max_per_star_bucket:
            continue
        buckets[bucket] = buckets.get(bucket, 0) + 1
        shortlist.append(ranked)
        if len(shortlist) >= settings.top_n:
            break

    if len(shortlist) < min(settings.top_n, len(scored)):
        for ranked in scored:
            if ranked not in shortlist:
                shortlist.append(ranked)
            if len(shortlist) >= settings.top_n:
                break

    price_order = {c.best.price_per_night: i for i, c in enumerate(sorted(clusters, key=lambda c: c.best.price_per_night))}
    for i, ranked in enumerate(shortlist, start=1):
        ranked.rank = i
        price_rank = price_order.get(ranked.cluster.best.price_per_night, 99) + 1
        ranked.reasons = _reasons(i, ranked.cluster, price_rank, len(scored))
    return shortlist
