"""One-off diagnostic: can Playwright reach Goibibo search at all from this machine?

Tries three chromium configurations and prints the first line of the outcome.
Delete after use.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.goibibo.com/hotels/find-hotels-in-goa/?checkin=2026-12-31&checkout=2027-01-03&rooms=1&adults=2&children=0"
PROFILE = Path(__file__).resolve().parent.parent / "browser_profile_probe"

CONFIGS = [
    ("default", ["--disable-blink-features=AutomationControlled", "--no-sandbox"], True),
    ("no-http2", ["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-http2"], True),
    ("no-route", ["--disable-blink-features=AutomationControlled", "--no-sandbox"], False),
]


async def attempt(label: str, args: list[str], use_route: bool) -> None:
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE / label),
            headless=True,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            viewport={"width": 1366, "height": 900},
            args=args,
        )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            if use_route:

                async def _route(route):
                    if route.request.resource_type in {"image", "media", "font"}:
                        await route.abort()
                    else:
                        await route.continue_()

                await page.route("**/*", _route)
            response = await page.goto(URL, wait_until="domcontentloaded", timeout=45000)
            title = await page.title()
            text = (await page.inner_text("body"))[:160].replace("\n", " ")
            print(f"[{label}] status={response.status if response else None} title={title!r} body={text!r}")
        except Exception as exc:  # noqa: BLE001
            print(f"[{label}] FAIL {type(exc).__name__}: {str(exc).splitlines()[0]}")
        finally:
            await ctx.close()


async def main() -> int:
    for label, args, use_route in CONFIGS:
        await attempt(label, args, use_route)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
