"""Price normalisation shared by the live scraper and the demo fixtures.

Goibibo (and most Indian OTAs) show a per-night rate *excluding* taxes, then add
a taxes/fees block for the whole stay. Every site is converted to the same
basis: tax-inclusive price per night, so the comparison is apples to apples.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")


def per_night_total(
    base_per_night: Decimal, taxes_total: Decimal, nights: int
) -> tuple[Decimal, Decimal]:
    """Return (tax-inclusive price per night, tax-inclusive total for the stay)."""
    if nights < 1:
        raise ValueError("nights must be >= 1")
    total = (base_per_night * nights + taxes_total).quantize(Decimal("1"), ROUND_HALF_UP)
    per_night = (total / nights).quantize(Decimal("1"), ROUND_HALF_UP)
    return per_night, total


def savings(best: Decimal, other: Decimal) -> Decimal:
    return max(ZERO, (other - best).quantize(Decimal("1"), ROUND_HALF_UP))


def inr(amount: Decimal) -> str:
    """Indian digit grouping: 1234567 -> 12,34,567."""
    n = int(amount)
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts: list[str] = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    parts.insert(0, head)
    return ",".join(parts) + "," + tail
