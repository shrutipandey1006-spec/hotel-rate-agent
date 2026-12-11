from __future__ import annotations

import asyncio
import gzip
import json
from datetime import date
from types import SimpleNamespace

import pytest

from hotel_agent.config import Settings
from hotel_agent.models import SearchQuery
from hotel_agent.providers.gemini_search import GeminiSearchProvider
from hotel_agent.providers.goibibo import GoibiboProvider
from hotel_agent.providers.mock import MockProvider
from hotel_agent.providers.registry import build_providers

SOURCES = (
    "https://www.goibibo.com/hotels/casa-anjuna",
    "https://www.agoda.com/casa-anjuna",
)

PAYLOAD = {
    "hotels": [
        {
            "name": "Casa Anjuna",
            "area": "Anjuna",
            "stars": 3,
            "guest_rating": 4.4,
            "review_count": 268,
            "property_type": "homestay",
            "meal_plan": "Breakfast included",
            "free_cancellation": True,
            "offers": [
                {
                    "site": "Goibibo",
                    "price_per_night_inr": "2688",
                    "url": SOURCES[0],
                },
                {
                    "site": "agoda",
                    "price_per_night_inr": 3024,
                    "url": SOURCES[1],
                },
            ],
        }
    ]
}

KAYAK_HTML = """
<script type="application/ld+json">
{"@context": "http://schema.org", "@type": "Hotel",
 "name": "Novotel Goa Candolim",
 "url": "https://www.kayak.co.in/Candolim-Hotels-Novotel.2001794.ksp",
 "priceRange": "₹ 9,733", "starRating": "5",
 "address": {"@type": "PostalAddress", "addressLocality": "Candolim"},
 "aggregateRating": {"@type": "AggregateRating", "bestRating": "10.0",
                     "ratingValue": "8.0", "ratingCount": "1674"},
 "description": "resort with pool"}
</script>
<script type="application/ld+json">
{"@context": "http://schema.org", "@type": "Hotel",
 "name": "No Price Hotel", "url": "https://www.kayak.co.in/x.1.ksp"}
</script>
"""

DDG_HTML = (
    '<a rel="nofollow" class="result__a" '
    'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.kayak.co.in%2FGoa-India-Hotels.1628.dr.html'
    '&amp;rut=abc">Goa hotels</a>'
)

BOOKING_HTML = """
<div data-testid="hotel">
  <a href="https://www.booking.com/hotel/in/novotel-goa-panjim.en-gb.html?aid=1&amp;label=x">
    <h3 class="title">Novotel Goa Panjim</h3>
    <div data-testid="hotelAddress"><span>Hotel in Panaji</span></div>
  </a>
  <div aria-label="5 out of 5 stars"></div>
  <div>Scored out of 10, guest rating 8.3</div>
  <div>237 reviews</div>
  <div data-testid="hotelPrice" class="price">From <span>₹ 19,999</span> per night</div>
</div>
<div data-testid="hotel">
  <a href="https://www.booking.com/hotel/in/no-price.en-gb.html?aid=1">
    <h3 class="title">No Price Inn</h3>
  </a>
</div>
"""


class FakeModels:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict] = []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class FakeClient:
    def __init__(self, models: FakeModels) -> None:
        self.aio = SimpleNamespace(models=models)


class FakeResponse:
    def __init__(self, text: str, status: int = 200, content: bytes | None = None) -> None:
        self.text = text
        self.status_code = status
        self.content = content if content is not None else text.encode()


class OfflineHttp:
    """Stands in for httpx.AsyncClient and fails like a dead network."""

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> OfflineHttp:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def get(self, *args, **kwargs):
        raise RuntimeError("offline test")


class MetaSearchHttp:
    """Serves DuckDuckGo then a Kayak page, so the fallback runs offline."""

    def __init__(self, *args, **kwargs) -> None:
        self.urls: list[str] = []

    async def __aenter__(self) -> MetaSearchHttp:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def get(self, url, **kwargs):
        self.urls.append(str(url))
        if "duckduckgo" in str(url):
            return FakeResponse(DDG_HTML)
        return FakeResponse(KAYAK_HTML)


class BookingHttp:
    """Fails the Kayak lookup, then serves a Booking city page."""

    def __init__(self, *args, **kwargs) -> None:
        self.urls: list[str] = []

    async def __aenter__(self) -> BookingHttp:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def get(self, url, **kwargs):
        self.urls.append(str(url))
        if "duckduckgo" in str(url):
            return FakeResponse("")
        return FakeResponse(BOOKING_HTML)


SITEMAP_INDEX = """
<sitemapindex><sitemap>
  <loc>https://www.kayak.co.in/sitemaps/kayak-in-hotel_static-city-hotels_city.xml.gz</loc>
</sitemap></sitemapindex>
"""

SITEMAP_CITY = """
<urlset><url>
  <loc>https://www.kayak.co.in/Kumbhalgarh-Hotels.99999.hotel.ksp</loc>
</url></urlset>
"""


class SitemapHttp:
    """Resolves a destination from KAYAK's public sitemap, no search engine."""

    def __init__(self, *args, **kwargs) -> None:
        self.urls: list[str] = []

    async def __aenter__(self) -> SitemapHttp:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def get(self, url, **kwargs):
        self.urls.append(str(url))
        if str(url).endswith("sitemap.xml"):
            return FakeResponse(SITEMAP_INDEX)
        if "/sitemaps/" in str(url):
            return FakeResponse(
                "", content=gzip.compress(SITEMAP_CITY.encode("utf-8"))
            )
        if "Kumbhalgarh-Hotels" in str(url):
            return FakeResponse(
                "<title>Kumbhalgarh Hotels from Rs 4,000/night | KAYAK</title>" + KAYAK_HTML
            )
        return FakeResponse("")


@pytest.fixture(autouse=True)
def _reset_grounding_timer():
    GeminiSearchProvider._grounding_off_until = 0.0
    yield
    GeminiSearchProvider._grounding_off_until = 0.0


def response(text: str, uris: tuple[str, ...] = SOURCES) -> SimpleNamespace:
    chunks = [
        SimpleNamespace(web=SimpleNamespace(uri=uri, title="listing")) for uri in uris
    ]
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(grounding_metadata=SimpleNamespace(grounding_chunks=chunks))],
    )


def query() -> SearchQuery:
    return SearchQuery(location="Goa", checkin=date(2026, 12, 20), checkout=date(2026, 12, 23))


def provider(
    settings: Settings,
    text: str | None = None,
    uris=SOURCES,
    http_factory=OfflineHttp,
) -> tuple[GeminiSearchProvider, FakeModels]:
    models = FakeModels(response=response(text if text is not None else json.dumps(PAYLOAD), uris))
    live = settings.model_copy(update={"gemini_api_key": "test-key", "hotel_agent_mode": "live"})
    return (
        GeminiSearchProvider(
            live, client_factory=lambda: FakeClient(models), http_factory=http_factory
        ),
        models,
    )


def run(provider: GeminiSearchProvider) -> object:
    return asyncio.run(provider.search(query()))


def test_grounded_json_becomes_one_offer_per_booking_site(settings: Settings):
    p, _ = provider(settings)
    result = run(p)
    assert result.error is None
    assert {o.provider for o in result.offers} == {"goibibo", "agoda"}
    assert result.raw_count == 1

    goibibo = next(o for o in result.offers if o.provider == "goibibo")
    assert goibibo.name == "Casa Anjuna"
    assert int(goibibo.price_per_night) == 2688
    assert int(goibibo.price_total) == 2688 * 3
    assert goibibo.property_type == "homestay"
    assert goibibo.free_cancellation is True
    assert goibibo.review_count == 268
    assert goibibo.raw["grounded"] is True


def test_json_is_recovered_from_a_markdown_fence(settings: Settings):
    fenced = "Here you go:\n```json\n" + json.dumps(PAYLOAD) + "\n```\n"
    p, _ = provider(settings, text=fenced)
    result = run(p)
    assert result.error is None
    assert len(result.offers) == 2


def test_records_without_a_real_url_or_price_are_dropped(settings: Settings):
    payload = {
        "hotels": [
            {
                "name": "No Link Stay",
                "offers": [{"site": "agoda", "price_per_night_inr": 3000, "url": ""}],
            },
            {
                "name": "Bad Price Stay",
                "offers": [{"site": "agoda", "price_per_night_inr": 10, "url": SOURCES[1]}],
            },
            {
                "name": "Fine Stay",
                "offers": [{"site": "Booking.com", "price_per_night_inr": 4100, "url": SOURCES[1]}],
            },
        ]
    }
    p, _ = provider(settings, text=json.dumps(payload))
    result = run(p)
    assert result.error is None
    assert [o.name for o in result.offers] == ["Fine Stay"]
    assert result.offers[0].provider == "booking"


def test_single_offer_shape_is_accepted(settings: Settings):
    payload = {
        "hotels": [
            {
                "name": "Palm Grove",
                "price_per_night_inr": 3237,
                "url": SOURCES[1],
                "site": "agoda",
            }
        ]
    }
    p, _ = provider(settings, text=json.dumps(payload))
    result = run(p)
    assert result.error is None
    assert int(result.offers[0].price_per_night) == 3237


def test_unusable_answer_is_a_reported_error_not_a_crash(settings: Settings):
    p, _ = provider(settings, text="I could not find any hotels.")
    result = run(p)
    assert result.offers == []
    assert result.error is not None and result.error.startswith("no-offers")


def test_missing_key_is_a_reported_error(settings: Settings):
    live = settings.model_copy(update={"hotel_agent_mode": "live"})
    result = asyncio.run(GeminiSearchProvider(live).search(query()))
    assert result.offers == []
    assert result.error and "GEMINI_API_KEY" in result.error


def test_quota_error_is_classified_and_falls_back_across_models(settings: Settings):
    models = FakeModels(error=Exception("429 RESOURCE_EXHAUSTED: quota exceeded"))
    live = settings.model_copy(
        update={
            "gemini_api_key": "test-key",
            "hotel_agent_mode": "live",
            "gemini_model": "gemini-3.5-flash",
            "gemini_fallback_models": "gemini-3.5-flash-lite",
        }
    )
    provider_ = GeminiSearchProvider(
        live, client_factory=lambda: FakeClient(models), http_factory=OfflineHttp
    )
    result = asyncio.run(provider_.search(query()))
    assert result.error is not None and result.error.startswith("quota:")
    assert [c["model"] for c in models.calls] == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
    # A quota wall disables the grounded tier for a while instead of retrying it.
    assert GeminiSearchProvider._grounding_off_until > 0


def test_falls_back_to_live_metasearch_when_grounding_is_blocked(settings: Settings):
    models = FakeModels(error=Exception("429 RESOURCE_EXHAUSTED: quota exceeded"))
    live = settings.model_copy(update={"gemini_api_key": "test-key", "hotel_agent_mode": "live"})
    provider_ = GeminiSearchProvider(
        live, client_factory=lambda: FakeClient(models), http_factory=MetaSearchHttp
    )
    result = asyncio.run(provider_.search(query()))
    assert result.error is None
    assert len(result.offers) == 1
    offer = result.offers[0]
    assert offer.provider == "kayak"
    assert offer.name == "Novotel Goa Candolim"
    assert int(offer.price_per_night) == 9733
    assert offer.guest_rating == 4.0
    assert offer.stars == 5
    assert offer.area == "Candolim"
    assert offer.property_type == "resort"


def test_sitemap_resolves_a_destination_without_a_search_engine(settings: Settings):
    models = FakeModels(error=Exception("429 RESOURCE_EXHAUSTED: quota exceeded"))
    live = settings.model_copy(update={"gemini_api_key": "test-key", "hotel_agent_mode": "live"})
    cache = GeminiSearchProvider(live)._cache()
    if cache:
        cache.delete("kayak-city|kumbhalgarh")
    http = SitemapHttp()
    provider_ = GeminiSearchProvider(
        live, client_factory=lambda: FakeClient(models), http_factory=lambda *a, **k: http
    )
    q = SearchQuery(
        location="Kumbhalgarh", checkin=date(2026, 12, 20), checkout=date(2026, 12, 23)
    )
    result = asyncio.run(provider_.search(q))
    assert result.error is None
    assert [o.name for o in result.offers] == ["Novotel Goa Candolim"]
    assert any("sitemap.xml" in url for url in http.urls)
    assert any("Kumbhalgarh-Hotels" in url for url in http.urls)
    assert not any("duckduckgo" in url for url in http.urls)


def test_a_page_for_another_destination_is_rejected():
    page = "<title>Hotels in Pune | KAYAK</title>"
    assert GeminiSearchProvider._page_mentions(page, "Goa") is False
    assert GeminiSearchProvider._page_mentions("<title>Goa Hotels | KAYAK</title>", "Goa")


def test_kayak_schema_org_hotels_are_mapped(settings: Settings):
    records = GeminiSearchProvider._kayak_records(KAYAK_HTML)
    assert len(records) == 1
    record = records[0]
    assert record["name"] == "Novotel Goa Candolim"
    assert record["offers"][0]["price_per_night_inr"] == "9733"
    assert record["guest_rating"] == 4.0
    assert record["review_count"] == 1674


def test_booking_city_page_is_the_second_live_fallback(settings: Settings):
    models = FakeModels(error=Exception("429 RESOURCE_EXHAUSTED: quota exceeded"))
    live = settings.model_copy(update={"gemini_api_key": "test-key", "hotel_agent_mode": "live"})
    provider_ = GeminiSearchProvider(
        live, client_factory=lambda: FakeClient(models), http_factory=BookingHttp
    )
    result = asyncio.run(provider_.search(query()))
    assert result.error is None
    assert len(result.offers) == 1
    offer = result.offers[0]
    assert offer.provider == "booking"
    assert offer.name == "Novotel Goa Panjim"
    assert offer.area == "Panaji"
    assert int(offer.price_per_night) == 19999
    assert offer.guest_rating == 4.2
    assert offer.stars == 5
    assert offer.raw["via"] == "live-booking"
    assert offer.url.startswith("https://www.booking.com/hotel/in/")
    assert "&amp;" not in offer.url


def test_booking_cards_require_name_price_and_link():
    records = GeminiSearchProvider._booking_records(BOOKING_HTML)
    assert [record["name"] for record in records] == ["Novotel Goa Panjim"]
    assert records[0]["offers"][0]["site"] == "booking"
    assert records[0]["review_count"] == 237


def test_registry_defaults_live_to_gemini(settings: Settings):
    live = settings.model_copy(update={"hotel_agent_mode": "live"})
    providers = build_providers(live)
    assert len(providers) == 1
    assert isinstance(providers[0], GeminiSearchProvider)


def test_registry_can_still_select_goibibo(settings: Settings):
    live = settings.model_copy(
        update={"hotel_agent_mode": "live", "live_provider": "goibibo"}
    )
    assert isinstance(build_providers(live)[0], GoibiboProvider)


def test_mock_mode_still_fans_out_over_demo_sites(settings: Settings):
    providers = build_providers(settings)
    assert len(providers) == 4
    assert all(isinstance(p, MockProvider) for p in providers)
