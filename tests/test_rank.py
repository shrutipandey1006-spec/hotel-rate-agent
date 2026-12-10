from datetime import date

from hotel_agent.config import Settings
from hotel_agent.models import SearchQuery
from hotel_agent.phases.cluster import run_cluster
from hotel_agent.phases.rank import run_rank

from tests.conftest import offer


def clusters(settings: Settings):
    offers = [
        offer("Luxury Palace", "goibibo", 25000, stars=5, rating=4.8, reviews=4000),
        offer("Luxury Palace", "booking", 27000, stars=5, rating=4.8, reviews=4000),
        offer("Mid Range", "goibibo", 7000, stars=4, rating=4.5, reviews=900),
        offer("Budget Stay", "goibibo", 1500, stars=2, rating=4.1, reviews=1500),
        offer("Homestay Charm", "agoda", 3000, stars=3, rating=4.7, reviews=200, property_type="homestay"),
        offer("Another 3 star", "goibibo", 3200, stars=3, rating=3.9, reviews=300),
        offer("Another 4 star", "goibibo", 7600, stars=4, rating=4.2, reviews=400),
    ]
    return run_cluster(offers, settings)


def test_returns_at_most_top_n(settings: Settings):
    ranked = run_rank(clusters(settings), settings)
    assert len(ranked) == settings.top_n
    assert [r.rank for r in ranked] == list(range(1, len(ranked) + 1))


def test_diversity_guard_limits_per_star_bucket(settings: Settings):
    ranked = run_rank(clusters(settings), settings)
    buckets: dict[str, int] = {}
    for item in ranked:
        bucket = "budget" if (item.cluster.stars or 3) <= 2.5 else str(item.cluster.stars)
        buckets[bucket] = buckets.get(bucket, 0) + 1
    assert all(count <= settings.max_per_star_bucket for count in buckets.values())


def test_cheapest_sort(settings: Settings):
    ranked = run_rank(clusters(settings), settings, sort="cheapest")
    prices = [r.cluster.best.price_per_night for r in ranked]
    assert prices == sorted(prices)


def test_scores_and_reasons_present(settings: Settings):
    ranked = run_rank(clusters(settings), settings)
    for item in ranked:
        assert 0 <= item.score <= 1.5
        assert item.reasons


def test_empty_input(settings: Settings):
    assert run_rank([], settings) == []
