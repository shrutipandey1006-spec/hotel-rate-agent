"""Gemini live search provider: real hotels, prices and links.

Two backends, preferred first:

  1. **Gemini + Google Search grounding.** Gemini runs the search itself and
     returns a structured shortlist with the pages it read.
  2. **Live metasearch fallback.** If the Gemini key has no search-tool quota
     (Google bills for grounding; a free key gets `429 RESOURCE_EXHAUSTED`),
     we fetch a live metasearch page server-side and read its schema.org Hotel
     data. No browser, no Goibibo, no API key.

Gemini remains in the loop either way: it writes the comparison in the narrate
phase. Normalise -> cluster -> rank stay deterministic Python, so price sanity,
dedupe and ranking behave exactly as in the demo path.

Honesty rules:
  - No invented data: every offer needs a real http(s) URL and a sane price.
  - Quota / network / parse failures become ProviderResult.error, never
    exceptions, so the pipeline keeps its "partial failure is normal" contract.
"""

from __future__ import annotations

import asyncio
import gzip
import html as html_lib
import json
import re
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import unquote

import httpx

from hotel_agent.config import CACHE_DIR, Settings
from hotel_agent.models import HotelOffer, ProviderResult, SearchQuery
from hotel_agent.providers.base import ProviderError

MIN_PER_NIGHT = Decimal(500)
MAX_PER_NIGHT = Decimal(200_000)

_JSON_RE = re.compile(r"\{.*\}", re.S)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_LDJSON_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_KAYAK_URL_RE = re.compile(r"https?://www\.kayak\.co\.in/[^\"'&]*?Hotels\.\d+\.dr\.html")
_KAYAK_SITEMAP_INDEX = "https://www.kayak.co.in/sitemap.xml"
_KAYAK_DEST_SITEMAPS = ("hotel_static-broad-region", "hotel_static-city-hotels_city")
_KAYAK_DEST_RE = re.compile(
    r"https://www\.kayak\.co\.in/(?P<place>[A-Za-z0-9_-]+?)-Hotels\.\d+\.(?:dr\.html|hotel\.ksp)"
)
_KAYAK_INDEX_TTL = 24 * 3600
_LOC_RE = re.compile(r"<loc>([^<]+)</loc>")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_DDG_REDIRECT_RE = re.compile(r"uddg=([^&\"]+)")
_BOOKING_BLOCK = 'data-testid="hotel"'
_BOOKING_LINK_RE = re.compile(r'<a[^>]+href="(https://www\.booking\.com/hotel/[^"]+)"', re.S)
_BOOKING_H3_RE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_BOOKING_ADDR_RE = re.compile(r'data-testid="hotelAddress"[^>]*>(.*?)</div>', re.S)
_BOOKING_PRICE_RE = re.compile(r'data-testid="hotelPrice"[^>]*>(.*?)</div>', re.S)
_BOOKING_RATING_RE = re.compile(r"guest rating ([\d.]+)")
_BOOKING_REVIEWS_RE = re.compile(r"([\d,]+)\s+reviews")
_BOOKING_STARS_RE = re.compile(r'aria-label="([\d.]+) out of 5 stars"')
_SITES = {
    "goibibo": "goibibo",
    "go ibibo": "goibibo",
    "make my trip": "makemytrip",
    "makemytrip": "makemytrip",
    "mmt": "makemytrip",
    "agoda": "agoda",
    "booking": "booking",
    "booking.com": "booking",
    "hotels.com": "hotels",
    "expedia": "expedia",
    "yatra": "yatra",
    "cleartrip": "cleartrip",
    "ixigo": "ixigo",
    "oyo": "oyo",
    "trip.com": "trip",
    "kayak": "kayak",
}
_TYPES = {"hotel", "homestay", "resort", "villa", "apartment"}
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SYSTEM = """\
You are a hotel price researcher with Google Search.
Find real, currently bookable hotels and homestays and report their current prices
from the booking sites that list them (Goibibo, MakeMyTrip, Agoda, Booking.com,
Hotels.com, Expedia, Yatra, Cleartrip, Ixigo).

Return ONE JSON object and nothing else -- no markdown, no commentary:
{"hotels":[
  {"name":"Casa Anjuna","area":"Anjuna","stars":3.0,"guest_rating":4.4,
   "review_count":268,"property_type":"homestay","meal_plan":"Breakfast included",
   "free_cancellation":true,
   "offers":[{"site":"goibibo","price_per_night_inr":2688,"url":"https://..."}]}
]}

Rules:
- 8 to 15 distinct properties for the requested city and dates.
- price_per_night_inr is an integer: the tax-inclusive price for one room for the
  whole stay divided by the number of nights. No currency symbols, no ranges.
- url must be the exact listing page you saw that price on. Never invent a URL.
- Add one offer per booking site you actually saw for that property.
- Never invent a property, a price, a rating or a URL. Omit what you did not see.
- If nothing useful is found, return {"hotels":[]}.
"""


class GeminiSearchProvider:
    """HotelProvider backed by Gemini web search, with a live metasearch fallback."""

    name = "gemini"

    # Once Google says "no search-tool quota", retrying on every query wastes a
    # round trip. Skip the grounded tier for a while instead.
    _grounding_off_until = 0.0

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[], Any] | None = None,
        http_factory: Callable[..., httpx.AsyncClient] | None = None,
    ) -> None:
        self.settings = settings
        self._client_factory = client_factory
        self._http_factory = http_factory or httpx.AsyncClient
        self._kayak_index: list[tuple[str, str]] | None = None
        self._kayak_index_at = 0.0

    # ------------------------------------------------------------------ public
    async def search(self, query: SearchQuery) -> ProviderResult:
        started = time.perf_counter()
        if not self.settings.llm_ready:
            return self._result(
                started, error="no GEMINI_API_KEY configured (live search needs a Gemini key)"
            )

        cache = self._cache()
        key = f"gemini|{self.settings.gemini_model}|{query.model_dump_json()}"
        raw = cache.get(key) if cache else None

        try:
            if raw is None:
                raw = await self._fetch(query)
                if cache:
                    cache.set(key, raw, expire=self.settings.cache_ttl_min * 60)
            offers = self._offers(raw, query)
        except ProviderError as exc:
            return self._result(started, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a provider must never crash the run
            return self._result(started, error=f"error: {type(exc).__name__}: {exc}")

        if not offers:
            return self._result(
                started,
                error="no-offers: live search returned no usable prices",
                raw_count=len(raw.get("hotels", [])),
            )
        return self._result(started, offers=offers, raw_count=len(raw.get("hotels", [])))

    # -------------------------------------------------------------- retrieval
    async def _fetch(self, query: SearchQuery) -> dict:
        errors: list[str] = []

        if self.settings.live_search_grounding and time.monotonic() >= type(self)._grounding_off_until:
            try:
                records, sources = await self._grounded(query)
                return {"hotels": records, "sources": sources, "via": "gemini-search"}
            except ProviderError as exc:
                message = str(exc)
                errors.append(message)
                if message.startswith(("quota:", "auth:")):
                    type(self)._grounding_off_until = time.monotonic() + 600

        try:
            records = await self._metasearch(query)
            if records:
                return {"hotels": records, "sources": [], "via": "live-kayak"}
            errors.append("no-offers: live metasearch returned no hotels")
        except Exception as exc:  # noqa: BLE001 - report, never crash
            errors.append(f"live: {type(exc).__name__}: {str(exc)[:120]}")

        try:
            records = await self._booking(query)
            if records:
                return {"hotels": records, "sources": [], "via": "live-booking"}
            errors.append("no-offers: Booking city page returned no hotels")
        except Exception as exc:  # noqa: BLE001 - report, never crash
            errors.append(f"live: {type(exc).__name__}: {str(exc)[:120]}")

        raise ProviderError(" | ".join(errors) or "no-offers: live search unavailable")

    # ------------------------------------------------------- tier 1: Gemini
    async def _grounded(self, query: SearchQuery) -> tuple[list[dict], list[str]]:
        try:
            from google.genai import types
        except ImportError as exc:  # pragma: no cover - depends on install
            raise ProviderError("google-genai is not installed: pip install google-genai") from exc

        client = self._client()
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
            system_instruction=SYSTEM,
        )
        prompt = self._prompt(query)

        last_error: Exception | None = None
        parse_failed = False
        for model in self.settings.model_candidates:
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model, contents=prompt, config=config
                    ),
                    timeout=55,
                )
            except Exception as exc:  # noqa: BLE001 - try the next model
                last_error = exc
                continue
            records = self._parse(getattr(response, "text", None) or "")
            if records:
                return records, self._sources(response)
            parse_failed = True

        if parse_failed:
            raise ProviderError("no-offers: Gemini returned no usable hotel JSON")
        raise ProviderError(self._classify(last_error))

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        from google import genai

        return genai.Client(api_key=self.settings.gemini_api_key)

    def _prompt(self, query: SearchQuery) -> str:
        guests = f"{query.adults} adults"
        if query.children:
            guests += f" and {query.children} children"
        parts = [
            f"City: {query.location}, India.",
            f"Check-in: {query.checkin.isoformat()}, check-out: {query.checkout.isoformat()} "
            f"({query.nights} nights), {guests}, {query.rooms} room(s).",
            f"Today is {date.today().isoformat()}.",
            "Search now for hotels matching this stay and return the JSON object.",
        ]
        if query.max_price_per_night:
            parts.append(f"Budget: under Rs {int(query.max_price_per_night)} per night.")
        if query.min_rating:
            parts.append(f"Guest rating at least {query.min_rating}/5.")
        if query.property_types:
            parts.append(f"Property types wanted: {', '.join(query.property_types)}.")
        return "\n".join(parts)

    # --------------------------------------------- tier 2: live metasearch
    async def _metasearch(self, query: SearchQuery) -> list[dict]:
        urls: list[str] = []
        status = None
        async with self._http_factory(
            headers={"User-Agent": _UA, "Accept-Language": "en-IN,en;q=0.9"},
            timeout=40,
            follow_redirects=True,
        ) as client:
            urls = await self._kayak_city_urls(client, query.location)
            for city_url in urls:
                response = await client.get(
                    city_url,
                    params={
                        "checkin": query.checkin.isoformat(),
                        "checkout": query.checkout.isoformat(),
                        "guests": query.adults + query.children,
                        "rooms": query.rooms,
                        "currency": "INR",
                    },
                )
                status = response.status_code
                if not self._page_mentions(response.text, query.location):
                    continue
                records = self._kayak_records(response.text)
                if records:
                    return records
        raise ProviderError(
            f"live-metasearch: no hotel data for {query.location!r} (HTTP {status})"
        )

    @staticmethod
    def _page_mentions(html: str, location: str) -> bool:
        """Reject a page that silently fell back to some other destination."""
        title = _TITLE_RE.search(html)
        if title is None:
            return True
        words = [w for w in re.split(r"\W+", location.lower()) if len(w) > 2]
        text = html_lib.unescape(title.group(1)).lower()
        return not words or any(word in text for word in words)

    async def _kayak_city_urls(self, client: httpx.AsyncClient, location: str) -> list[str]:
        """Resolve a destination to KAYAK pages without a search engine.

        KAYAK publishes its destination pages in sitemaps, so the provider can
        build a small city/region index once per process and look the name up
        directly. DuckDuckGo is only a last resort if the sitemap is unreachable.
        """
        cache = self._cache()
        key = f"kayak-city|{location.lower()}"
        cached = cache.get(key) if cache else None
        if isinstance(cached, str) and cached:
            return [cached]

        urls = await self._kayak_sitemap_urls(client, location)
        if not urls:
            urls = [await self._kayak_search_url(client, location)]
        if cache and urls:
            cache.set(key, urls[0], expire=7 * 24 * 3600)
        return urls

    async def _kayak_sitemap_urls(
        self, client: httpx.AsyncClient, location: str
    ) -> list[str]:
        if self._kayak_index is None or time.monotonic() - self._kayak_index_at > _KAYAK_INDEX_TTL:
            self._kayak_index = await self._load_kayak_index(client)
            self._kayak_index_at = time.monotonic()
        slug = self._slug(location)
        if not slug:
            return []

        ranked: list[tuple[int, int, str]] = []
        for place_key, url in self._kayak_index:
            score = self._destination_score(place_key, slug)
            if score is not None:
                # Prefer KAYAK's broad-region page (a state, e.g. Goa) when the
                # city and region names tie.
                ranked.append((score, 0 if url.endswith(".dr.html") else 1, url))
        ranked.sort()

        urls: list[str] = []
        for _, _, url in ranked:
            if url not in urls:
                urls.append(url)
            if len(urls) == 3:
                break
        return urls

    async def _load_kayak_index(self, client: httpx.AsyncClient) -> list[tuple[str, str]]:
        try:
            index = await client.get(_KAYAK_SITEMAP_INDEX)
            sitemaps = [
                loc
                for loc in _LOC_RE.findall(index.text)
                if any(marker in loc for marker in _KAYAK_DEST_SITEMAPS)
            ]
        except Exception:  # noqa: BLE001 - sitemap is optional
            return []

        entries: list[tuple[str, str]] = []
        for sitemap in sitemaps:
            try:
                response = await client.get(sitemap)
                xml = gzip.decompress(response.content).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 - skip a broken sitemap
                continue
            for match in _KAYAK_DEST_RE.finditer(xml):
                place_key = self._slug(match.group("place"))
                if place_key:
                    entries.append((place_key, match.group(0)))
        return entries

    @staticmethod
    def _destination_score(place_key: str, slug: str) -> int | None:
        if place_key == slug:
            return 0
        parts = set(place_key.split("-"))
        wanted = set(slug.split("-"))
        if wanted and wanted <= parts:
            return 1 + len(parts - wanted)
        if place_key.startswith(f"{slug}-") or place_key.endswith(f"-{slug}"):
            return 5 + len(parts - wanted)
        return None

    async def _kayak_search_url(self, client: httpx.AsyncClient, location: str) -> str:
        lookup = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": f"site:kayak.co.in {location} hotels", "kl": "in-en"},
        )
        html = lookup.text
        candidates: list[str] = []
        for match in _DDG_REDIRECT_RE.finditer(html):
            target = unquote(match.group(1))
            candidates += _KAYAK_URL_RE.findall(target)
        candidates += _KAYAK_URL_RE.findall(html)

        chosen = next((url for url in candidates if url.startswith("https://")), None)
        if not chosen:
            raise ProviderError(
                f"live-metasearch: could not resolve a city page for {location!r}"
            )
        return chosen

    @staticmethod
    def _kayak_records(html: str) -> list[dict]:
        """schema.org Hotel blocks -> records in the Gemini JSON shape."""
        records: list[dict] = []
        for block in _LDJSON_RE.findall(html):
            try:
                data = json.loads(block)
            except json.JSONDecodeError:
                continue
            for item in data if isinstance(data, list) else [data]:
                if not isinstance(item, dict) or item.get("@type") != "Hotel":
                    continue
                record = _kayak_hotel(item)
                if record is not None:
                    records.append(record)
        return records

    # ------------------------------------------------ tier 3: Booking city page
    async def _booking(self, query: SearchQuery) -> list[dict]:
        slug = self._slug(query.location)
        if not slug:
            raise ProviderError("live-booking: empty city name")
        url = f"https://www.booking.com/city/in/{slug}.html"
        params = {
            "checkin": query.checkin.isoformat(),
            "checkout": query.checkout.isoformat(),
            "group_adults": query.adults,
            "group_children": query.children,
            "no_rooms": query.rooms,
            "selected_currency": "INR",
            "lang": "en-gb",
        }
        async with self._http_factory(
            headers={"User-Agent": _UA, "Accept-Language": "en-IN,en;q=0.9"},
            timeout=40,
            follow_redirects=True,
        ) as client:
            response = await client.get(url, params=params)
        records = self._booking_records(response.text)
        if not records:
            raise ProviderError(
                f"live-booking: no hotel data on the page (HTTP {response.status_code})"
            )
        return records

    @staticmethod
    def _booking_records(html: str) -> list[dict]:
        """Booking city-page cards -> records in the Gemini JSON shape."""
        starts = [match.start() for match in re.finditer(_BOOKING_BLOCK, html)]
        records: list[dict] = []
        for index, start in enumerate(starts):
            end = starts[index + 1] if index + 1 < len(starts) else len(html)
            record = _booking_hotel(html[start:end])
            if record is not None:
                records.append(record)
        return records

    @staticmethod
    def _slug(location: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", location.lower()).strip("-")

    # ----------------------------------------------------------- Gemini reply
    def _parse(self, text: str) -> list[dict]:
        if not text:
            return []
        cleaned = _FENCE_RE.sub("", text.strip())
        candidates = [cleaned]
        match = _JSON_RE.search(cleaned)
        if match:
            candidates.append(match.group(0))
        for blob in candidates:
            try:
                payload = json.loads(blob)
            except json.JSONDecodeError:
                continue
            hotels = payload.get("hotels") if isinstance(payload, dict) else payload
            if isinstance(hotels, list):
                return [h for h in hotels if isinstance(h, dict)]
        return []

    def _sources(self, response: Any) -> list[str]:
        uris: list[str] = []
        try:
            chunks = response.candidates[0].grounding_metadata.grounding_chunks or []
        except Exception:  # noqa: BLE001 - grounding metadata is optional
            return uris
        for chunk in chunks:
            uri = getattr(getattr(chunk, "web", None), "uri", None)
            if isinstance(uri, str) and uri.startswith("http") and uri not in uris:
                uris.append(uri)
        return uris

    # ---------------------------------------------------------------- mapping
    def _offers(self, raw: dict, query: SearchQuery) -> list[HotelOffer]:
        offers: list[HotelOffer] = []
        sources = raw.get("sources") or []
        via = raw.get("via")
        for hotel in raw.get("hotels", []):
            if not isinstance(hotel, dict):
                continue
            name = self._text(hotel.get("name"))
            if not name:
                continue
            for site_offer in self._site_offers(hotel):
                offer = self._to_offer(hotel, site_offer, query, sources, via)
                if offer is not None:
                    offers.append(offer)
        return offers

    @staticmethod
    def _site_offers(hotel: dict) -> list[dict]:
        offers = hotel.get("offers")
        if isinstance(offers, list):
            return [o for o in offers if isinstance(o, dict)]
        single = {
            "site": hotel.get("site"),
            "price_per_night_inr": hotel.get("price_per_night_inr"),
            "url": hotel.get("url") or hotel.get("source_url"),
        }
        return [single] if single["price_per_night_inr"] or single["url"] else []

    def _to_offer(
        self,
        hotel: dict,
        site_offer: dict,
        query: SearchQuery,
        sources: list[str],
        via: str | None = None,
    ) -> HotelOffer | None:
        name = self._text(hotel.get("name"))
        price = self._decimal(site_offer.get("price_per_night_inr"))
        url = self._text(site_offer.get("url"))
        if not name or price is None or not url:
            return None
        if not url.startswith(("http://", "https://")):
            return None
        if not (MIN_PER_NIGHT <= price <= MAX_PER_NIGHT):
            return None

        property_type = self._text(hotel.get("property_type")) or "hotel"
        property_type = property_type.lower().strip()
        if property_type not in _TYPES:
            property_type = "hotel"
        site = (self._text(site_offer.get("site")) or "web").lower()
        site = _SITES.get(site, site.replace(".", "").replace(" ", "")[:24] or "web")
        reviews = self._decimal(hotel.get("review_count"))

        return HotelOffer(
            provider=site,
            name=name,
            city=query.location.title(),
            area=self._text(hotel.get("area")),
            stars=self._float(hotel.get("stars")),
            guest_rating=self._float(hotel.get("guest_rating")),
            review_count=int(reviews) if reviews else None,
            price_per_night=price,
            price_total=(price * query.nights).quantize(Decimal("1")),
            taxes=None,
            room_type=self._text(hotel.get("room_type")),
            meal_plan=self._text(hotel.get("meal_plan")),
            free_cancellation=bool(hotel.get("free_cancellation", False)),
            property_type=property_type,  # type: ignore[arg-type]
            url=url,
            image=self._text(hotel.get("image")),
            raw={
                "site": site,
                "grounded": url in sources,
                "source_count": len(sources),
                "via": via,
            },
        )

    # ----------------------------------------------------------------- helpers
    def _cache(self):
        try:
            import diskcache

            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            return diskcache.Cache(str(CACHE_DIR / "providers"))
        except Exception:  # noqa: BLE001
            return None

    def _result(
        self,
        started: float,
        offers: list[HotelOffer] | None = None,
        error: str | None = None,
        raw_count: int = 0,
    ) -> ProviderResult:
        return ProviderResult(
            provider=self.name,
            offers=offers or [],
            error=error,
            latency_ms=int((time.perf_counter() - started) * 1000),
            raw_count=raw_count,
        )

    @staticmethod
    def _classify(exc: Exception | None) -> str:
        if exc is None:
            return "error: no Gemini model responded"
        text = str(exc)
        name = type(exc).__name__
        if "RESOURCE_EXHAUSTED" in text or "429" in text:
            return "quota: Gemini free-tier limit reached - retry in a minute or raise the limit"
        if "PERMISSION_DENIED" in text or "API key" in text or "403" in text:
            return f"auth: Gemini rejected the key ({text[:120]})"
        if "NOT_FOUND" in text or "404" in text:
            return f"model: {text[:120]}"
        if isinstance(exc, TimeoutError) or "Timeout" in name or "Connection" in name:
            return f"network: Gemini did not respond ({name})"
        return f"error: {name}: {text[:160]}"

    @staticmethod
    def _text(value: Any) -> str | None:
        if value is None or isinstance(value, bool):
            return None
        text = str(value).strip()
        return text or None

    @staticmethod
    def _decimal(value: Any) -> Decimal | None:
        if isinstance(value, dict):
            value = value.get("amount")
        if isinstance(value, list):
            value = value[0] if value else None
        try:
            if value is None or isinstance(value, bool):
                return None
            match = re.search(r"\d[\d,]*(?:\.\d+)?", str(value))
            if not match:
                return None
            return Decimal(match.group(0).replace(",", "")).quantize(Decimal("1"))
        except (InvalidOperation, TypeError, ValueError):
            return None

    @staticmethod
    def _float(value: Any) -> float | None:
        try:
            if value is None or isinstance(value, bool):
                return None
            return float(str(value).split()[0])
        except (ValueError, TypeError):
            return None


def _kayak_hotel(item: dict) -> dict | None:
    """Turn one schema.org Hotel object into our record shape."""
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        return None

    price = GeminiSearchProvider._decimal(item.get("priceRange"))
    if price is None:
        offers = item.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else None
        if isinstance(offers, dict):
            price = GeminiSearchProvider._decimal(offers.get("price") or offers.get("lowPrice"))
    if price is None:
        return None

    rating = item.get("aggregateRating") or {}
    value = GeminiSearchProvider._float(rating.get("ratingValue"))
    best = GeminiSearchProvider._float(rating.get("bestRating")) or 5.0
    guest_rating = round(value * 5.0 / best, 1) if value and best else None
    reviews = GeminiSearchProvider._decimal(rating.get("ratingCount"))

    address = item.get("address") or {}
    area = address.get("addressLocality") or address.get("addressRegion")

    image = item.get("image")
    if isinstance(image, list):
        image = image[0] if image else None

    text = f"{name} {item.get('description', '')}".lower()
    property_type = next((t for t in ("resort", "homestay", "villa", "apartment") if t in text), "hotel")

    url = item.get("url")
    if not isinstance(url, str) or not url.startswith("http"):
        return None

    return {
        "name": name.strip(),
        "area": area if isinstance(area, str) else None,
        "stars": GeminiSearchProvider._float(item.get("starRating")),
        "guest_rating": guest_rating,
        "review_count": int(reviews) if reviews else None,
        "property_type": property_type,
        "meal_plan": None,
        "free_cancellation": False,
        "image": image if isinstance(image, str) else None,
        "offers": [{"site": "kayak", "price_per_night_inr": str(price), "url": url}],
    }


def _clean_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def _booking_hotel(block: str) -> dict | None:
    """Turn one Booking.com city-page card into our record shape."""
    price_match = _BOOKING_PRICE_RE.search(block)
    name_match = _BOOKING_H3_RE.search(block)
    link_match = _BOOKING_LINK_RE.search(block)
    if price_match is None or name_match is None or link_match is None:
        return None

    name = _clean_html(name_match.group(1))
    price = GeminiSearchProvider._decimal(_clean_html(price_match.group(1)))
    url = html_lib.unescape(link_match.group(1))
    if not name or price is None or not url.startswith("http"):
        return None

    address = _BOOKING_ADDR_RE.search(block)
    area = _clean_html(address.group(1)) if address is not None else None
    if area:
        area = re.sub(r"^Hotel in(?: the)?\s+", "", area).strip() or None

    rating = _BOOKING_RATING_RE.search(block)
    guest_rating = round(float(rating.group(1)) / 2, 1) if rating is not None else None
    reviews = _BOOKING_REVIEWS_RE.search(block)
    stars = _BOOKING_STARS_RE.search(block)

    text = f"{name} {area or ''}".lower()
    property_type = next(
        (t for t in ("resort", "homestay", "villa", "apartment") if t in text), "hotel"
    )

    return {
        "name": name,
        "area": area,
        "stars": float(stars.group(1)) if stars is not None else None,
        "guest_rating": guest_rating,
        "review_count": int(reviews.group(1).replace(",", "")) if reviews else None,
        "property_type": property_type,
        "meal_plan": None,
        "free_cancellation": False,
        "offers": [{"site": "booking", "price_per_night_inr": str(price), "url": url}],
    }
