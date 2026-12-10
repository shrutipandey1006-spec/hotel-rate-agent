"""CLI: python -m hotel_agent "3 nights in Goa for 2 under 6000"."""

from __future__ import annotations

import argparse
import json

from hotel_agent.config import get_settings
from hotel_agent.models import SearchQuery
from hotel_agent.pipeline import compare


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hotel-agent", description=__doc__)
    parser.add_argument("request", nargs="?", help="plain-English request")
    parser.add_argument("--query-json", help="structured SearchQuery as JSON")
    parser.add_argument("--mode", choices=["mock", "live"], default=None)
    parser.add_argument("--json", action="store_true", help="print raw JSON instead of markdown")
    args = parser.parse_args(argv)

    if not args.request and not args.query_json:
        parser.error("give a request or --query-json")

    query = SearchQuery.model_validate_json(args.query_json) if args.query_json else None
    result = compare(request=args.request, query=query, mode=args.mode)

    if args.json:
        print(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        print(result.narrative)
        print("\n--- phases ---")
        for timing in result.timings:
            print(f"{timing.phase:<10} {timing.ms:>6} ms  {timing.detail}")
        for note in result.notes:
            print(f"note: {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
