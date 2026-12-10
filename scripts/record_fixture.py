"""Record a real Goibibo response into tests/fixtures for the contract tests.

Usage:
    set GOIBIBO_LIVE=1
    python scripts/record_fixture.py "Goa" 2026-12-20 2026-12-23 goa-live.json

It drives the same Playwright adapter production uses, so the saved payload is
genuine. If Goibibo serves a challenge page, the script prints the error and
exits non-zero instead of saving an empty fixture.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date
from pathlib import Path

from hotel_agent.config import Settings, get_settings
from hotel_agent.models import SearchQuery
from hotel_agent.providers.goibibo import GoibiboProvider


async def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    location, checkin, checkout = sys.argv[1], sys.argv[2], sys.argv[3]
    out = Path(sys.argv[4] if len(sys.argv) > 4 else "goibibo-live.json")

    settings: Settings = get_settings()
    settings = settings.model_copy(update={"hotel_agent_mode": "live", "goibibo_live": True})
    query = SearchQuery(location=location, checkin=date.fromisoformat(checkin), checkout=date.fromisoformat(checkout))

    provider = GoibiboProvider(settings)
    raw = await provider._respectful_scrape(query)
    records = provider._extract_records(raw)
    if not records:
        print("No records captured. The page probably changed or showed a challenge.")
        return 1

    target = Path(__file__).resolve().parent.parent / "artifacts" / out
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(records)} raw records to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
