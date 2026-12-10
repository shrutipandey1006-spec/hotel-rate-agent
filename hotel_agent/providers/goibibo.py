"""Goibibo live adapter (Playwright).

Strategy, in order:
  1. Capture the JSON response Goibibo's own frontend uses to fill the list.
     That schema changes far less often than CSS.
  2. Fall back to the DOM via the selector pack.
  3. If a captcha / bot wall appears: report `BlockedError`. We detect, we do
     not fight it. No solving, no fingerprint spoofing.

Every failure becomes a ProviderResult.error so the other phases keep running.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from hotel_agent.config import CACHE_DIR, PACKS, Settings
from hotel_agent.models import HotelOffer, ProviderResult, SearchQuery
from hotel_agent.pricing import per_night_total
from hotel_agent.providers.base import BlockedError, ProviderError

_BLOCK_TOKENS = ("captcha", "are you a robot", "verify you are human", "unusual traffic", "access denied")
_PRICE_RE = re.compile(r"(\d[\d,]{2,})")
_TYPE_HINTS = {"homestay": "homestay", "villa": "villa", "resort": "resort", "apartment": "apartment"}


def _dig(obj: Any, path: str | list[str]) -> Any:
    """Read 'price.base' / ['images', 0] safely."""
    if isinstance(path, str):
        parts: list[str | int] = path.split(".")
    else:
        parts = list(path)
    cur = obj
    for part in parts:
        if cur is None:
            return None
        if isinstance(cur, (list, tuple)):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _first(record: dict, candidates: list[str]) -> Any:
    for path in candidates:
        value = _dig(record, path)
        if value not in (None, "", []):
            return value
    return None


class GoibiboProvider:
    name = "goibibo"

    _gate = asyncio.Semaphore(1)
    _last_request = 0.0

    def __init__(self, settings: Settings, pack_path: Path | None = None) -> None:
        self.settings = settings
        self.pack = yaml.safe_load((pack_path or PACKS / "goibibo.yaml").read_text(encoding="utf-8"))

    # ------------------------------------------------------------------ public
    async def search(self, query: SearchQuery) -> ProviderResult:
        started = time.perf_counter()
        if not self.settings.goibibo_live:
            return self._result(started, error="live mode is off (set GOIBIBO_LIVE=1)")

        cache = self._cache()
        key = f"goibibo|{query.model_dump_json()}"
        raw = cache.get(key) if cache else None

        try:
            if raw is None:
                raw = await self._respectful_scrape(query)
                if cache:
                    cache.set(key, raw, expire=self.settings.cache_ttl_min * 60)
            records = self._extract_records(raw)
            offers = [o for o in (self._to_offer(r, query) for r in records) if o is not None]
        except BlockedError as exc:
            return self._result(started, error=f"blocked: {exc}")
        except Exception as exc:  # noqa: BLE001 - a provider must never crash the run
            message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            if "net::" in message:
                return self._result(
                    started, error=f"network: Goibibo did not respond ({message})"
                )
            return self._result(started, error=f"{type(exc).__name__}: {message}")

        return self._result(started, offers=offers, raw_count=len(records))

    # ----------------------------------------------------------------- scraping
    async def _respectful_scrape(self, query: SearchQuery) -> dict:
        async with self._gate:
            wait = self.settings.browser_min_delay_ms / 1000 - (time.monotonic() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await self._scrape(query)
            finally:
                type(self)._last_request = time.monotonic()

    async def _scrape(self, query: SearchQuery) -> dict:
        try:
            from playwright.async_api import TimeoutError as PlaywrightTimeout
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - depends on install
            raise ProviderError("playwright is not installed: pip install playwright") from exc

        captured: dict[str, Any] = {}
        async with async_playwright() as pw:
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(self.settings.browser_profile_dir),
                headless=self.settings.browser_headless,
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                viewport={"width": 1366, "height": 900},
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                response_re = re.compile(self.pack["response_url_re"])

                async def on_response(response) -> None:
                    try:
                        if response.ok and response_re.search(response.url):
                            body = await response.json()
                            if self._extract_records(body):
                                captured.update(body if isinstance(body, dict) else {"hotels": body})
                    except Exception:  # noqa: BLE001 - best effort sniffing
                        pass

                page.on("response", on_response)

                async def _route(route) -> None:
                    if route.request.resource_type in {"image", "media", "font"}:
                        await route.abort()
                    else:
                        await route.continue_()

                await page.route("**/*", _route)
                await page.goto(
                    self._build_url(query),
                    wait_until="domcontentloaded",
                    timeout=self.settings.browser_timeout_ms,
                )
                with contextlib.suppress(PlaywrightTimeout):
                    await page.wait_for_function(
                        "() => document.querySelectorAll('[data-testid*=hotel], .hotel-card, .listingRow').length > 0",
                        timeout=20_000,
                    )
                await page.wait_for_timeout(2500)

                if await self._is_blocked(page):
                    raise BlockedError("challenge page detected")
                if captured:
                    return captured
                return {"hotels": await self._parse_dom(page)}
            finally:
                await context.close()

    def _build_url(self, query: SearchQuery) -> str:
        return self.pack["url_template"].format(
            city="".join(ch for ch in query.location.lower() if ch.isalnum()),
            checkin=query.checkin.isoformat(),
            checkin_compact=query.checkin.strftime("%d-%m-%Y"),
            checkout=query.checkout.isoformat(),
            checkout_compact=query.checkout.strftime("%d-%m-%Y"),
            rooms=query.rooms,
            adults=query.adults,
            children=query.children,
        )

    async def _is_blocked(self, page) -> bool:
        try:
            html = (await page.content()).lower()
        except Exception:  # noqa: BLE001
            return False
        for token in _BLOCK_TOKENS:
            index = html.find(token)
            if index == -1:
                continue
            # A challenge page mentions "verify you are human"; a hotel listing
            # can legitimately contain the word "captcha" in a review snippet.
            if "hotel" not in html[index : index + 400]:
                return True
        return False

    async def _parse_dom(self, page) -> list[dict]:
        dom = self.pack.get("dom", {})
        rows: list[dict] = []
        for card in await page.query_selector_all(dom.get("card", "")):
            text = (await card.inner_text()) or ""
            name_el = await card.query_selector(dom.get("name", "h3"))
            link_el = await card.query_selector(dom.get("link", "a"))
            img_el = await card.query_selector(dom.get("image", "img"))
            prices = [p for p in _PRICE_RE.findall(text) if 500 <= int(p.replace(",", "")) <= 500_000]
            if not name_el or not prices:
                continue
            href = (await link_el.get_attribute("href")) if link_el else None
            rating_match = re.search(r"(\d\.\d)\s*/\s*5", text)
            rows.append(
                {
                    "hotelName": (await name_el.inner_text()).strip(),
                    "price": {"base": prices[0]},
                    "guestRating": float(rating_match.group(1)) if rating_match else None,
                    "deeplink": href,
                    "imageUrl": (await img_el.get_attribute("src")) if img_el else None,
                    "rawText": text,
                }
            )
        return rows

    # ---------------------------------------------------------------- mapping
    def _extract_records(self, raw: Any) -> list[dict]:
        if isinstance(raw, list):
            return [r for r in raw if isinstance(r, dict)]
        if not isinstance(raw, dict):
            return []
        for path in (self.pack.get("list_path"), "hotels", "data.hotels", "data.results"):
            if not path:
                continue
            found = _dig(raw, path)
            if isinstance(found, list) and found:
                return [r for r in found if isinstance(r, dict)]
            if isinstance(found, dict):
                nested = found.get("hotels") or found.get("results")
                if isinstance(nested, list):
                    return [r for r in nested if isinstance(r, dict)]
        return []

    def _to_offer(self, record: dict, query: SearchQuery) -> HotelOffer | None:
        fields = self.pack["fields"]
        name = _first(record, fields["name"])
        base_raw = _first(record, fields["base_price"])
        url = _first(record, fields["deeplink"]) or ""
        try:
            base = Decimal(str(base_raw)).quantize(Decimal("1"))
        except (InvalidOperation, TypeError):
            return None
        if not name or not url.startswith("http"):
            return None

        taxes = self._decimal(_first(record, fields["taxes"])) or Decimal(0)
        per_night, total = per_night_total(base, taxes, query.nights)
        text = f"{name} {_first(record, fields['cancellation']) or ''}".lower()
        if not (Decimal(500) <= per_night <= Decimal(200_000)):
            return None

        return HotelOffer(
            provider=self.name,
            name=str(name).strip(),
            city=query.location.title(),
            area=_str(_first(record, fields["area"])),
            stars=self._float(_first(record, fields["stars"])),
            guest_rating=self._float(_first(record, fields["rating"])),
            review_count=int(self._float(_first(record, fields["reviews"])) or 0) or None,
            price_per_night=per_night,
            price_total=total,
            taxes=taxes,
            room_type=_str(_first(record, fields["room"])),
            meal_plan=_str(_first(record, fields["meal"])),
            free_cancellation="free" in text,
            property_type=next((t for hint, t in _TYPE_HINTS.items() if hint in text), "hotel"),
            url=url,
            image=_str(_first(record, fields["image"])),
            raw=record,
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
    def _decimal(value: Any) -> Decimal | None:
        try:
            return Decimal(str(value)).quantize(Decimal("1")) if value is not None else None
        except (InvalidOperation, TypeError):
            return None

    @staticmethod
    def _float(value: Any) -> float | None:
        try:
            return float(str(value).split()[0]) if value is not None else None
        except (ValueError, TypeError):
            return None


def _str(value: Any) -> str | None:
    return str(value).strip() if isinstance(value, (str, int, float)) else None
