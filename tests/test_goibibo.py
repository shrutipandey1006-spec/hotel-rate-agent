from datetime import date

from hotel_agent.config import Settings
from hotel_agent.models import SearchQuery
from hotel_agent.providers.goibibo import GoibiboProvider

RAW = {
    "hotelName": "Test Beach Resort",
    "price": {"base": 4000, "taxes": 2160},
    "guestRating": 4.2,
    "reviewCount": 300,
    "locality": "Candolim",
    "starRating": 4,
    "deeplink": "https://www.goibibo.com/hotels/test",
    "images": ["https://images.example.com/1.jpg"],
    "rooms": [{"name": "Deluxe Room"}],
    "mealPlan": "Breakfast included",
    "cancellationPolicy": "Free cancellation",
}


def provider(settings: Settings) -> GoibiboProvider:
    return GoibiboProvider(settings)


def query() -> SearchQuery:
    return SearchQuery(location="Goa", checkin=date(2026, 12, 20), checkout=date(2026, 12, 23))


def test_maps_raw_payload_to_tax_inclusive_offer(settings: Settings):
    offer = provider(settings)._to_offer(RAW, query())
    assert offer is not None
    assert offer.name == "Test Beach Resort"
    # (4000 * 3 + 2160) / 3 = 4720 per night
    assert int(offer.price_per_night) == 4720
    assert int(offer.price_total) == 14160
    assert offer.free_cancellation is True
    assert offer.area == "Candolim"
    assert offer.property_type == "resort"
    assert offer.review_count == 300


def test_uses_selector_pack_fallbacks(settings: Settings):
    variant = {
        "name": "Alt Name Hotel",
        "pricePerNight": 2500,
        "rating": "4.0",
        "deeplink": "https://www.goibibo.com/alt",
        "type": "homestay",
    }
    offer = provider(settings)._to_offer(variant, query())
    assert offer is not None
    assert offer.name == "Alt Name Hotel"
    assert offer.property_type == "hotel"  # hint comes from the name/cancellation text


def test_rejects_records_without_price_or_url(settings: Settings):
    broken = {**RAW, "price": {"base": "N/A"}}
    assert provider(settings)._to_offer(broken, query()) is None
    assert provider(settings)._to_offer({**RAW, "deeplink": ""}, query()) is None


def test_rejects_absurd_prices(settings: Settings):
    cheap = {**RAW, "price": {"base": 10}}
    assert provider(settings)._to_offer(cheap, query()) is None


def test_extract_records_handles_common_shapes(settings: Settings):
    p = provider(settings)
    assert p._extract_records({"data": {"hotels": [RAW]}}) == [RAW]
    assert p._extract_records([RAW, "junk"]) == [RAW]
    assert p._extract_records({"unexpected": True}) == []


def test_url_builder_includes_dates_and_occupancy(settings: Settings):
    url = provider(settings)._build_url(query())
    assert "2026-12-20" in url
    assert "rooms=1" in url
    assert "adults=2" in url
    assert "goa" in url


def test_live_disabled_is_a_reported_error(settings: Settings):
    disabled = settings.model_copy(update={"hotel_agent_mode": "live", "goibibo_live": False})
    result = __import__("asyncio").run(GoibiboProvider(disabled).search(query()))
    assert result.error and "GOIBIBO_LIVE" in result.error
    assert result.offers == []
