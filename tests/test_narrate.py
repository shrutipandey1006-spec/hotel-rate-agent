from decimal import Decimal

from hotel_agent.config import Settings
from hotel_agent.models import SearchQuery
from hotel_agent.phases.narrate import price_grounded, template_narrative
from hotel_agent.phases.cluster import run_cluster
from hotel_agent.phases.rank import run_rank
from hotel_agent.pricing import inr

from tests.conftest import offer


def ranked(settings: Settings, query: SearchQuery):
    offers = [
        offer("Casa Anjuna Homestay", "goibibo", 2400, property_type="homestay"),
        offer("Casa Anjuna Homestay", "booking", 2700, property_type="homestay"),
    ]
    return run_rank(run_cluster(offers, settings), settings)


def test_template_has_links_and_prices(settings: Settings, goa_query: SearchQuery):
    items = ranked(settings, goa_query)
    result = template_narrative(goa_query, items, [])
    assert "Casa Anjuna Homestay" in result
    assert "https://example.com" in result
    assert f"Rs {inr(items[0].cluster.best.price_per_night)}" in result


def test_grounding_accepts_payload_numbers(settings: Settings, goa_query: SearchQuery):
    items = ranked(settings, goa_query)
    price = int(items[0].cluster.best.price_per_night)
    assert price_grounded(f"Stay for Rs {price}/night", items, goa_query)


def test_grounding_rejects_invented_price(settings: Settings, goa_query: SearchQuery):
    items = ranked(settings, goa_query)
    assert not price_grounded("Only Rs 999/night", items, goa_query)
    assert not price_grounded("Just ₹1,23,456 total", items, goa_query)


def test_empty_result_explains_provider_errors(settings: Settings, goa_query: SearchQuery):
    from hotel_agent.models import ProviderResult

    text = template_narrative(
        goa_query, [], [ProviderResult(provider="goibibo", error="blocked: challenge page")]
    )
    assert "No stays matched" in text
    assert "blocked" in text
