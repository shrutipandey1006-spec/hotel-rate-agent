"""Phase 5 - narrate: the only place the LLM writes prose.

Hard rule: every rupee amount in the answer must exist in the ranked JSON.
If Gemini is unavailable or breaks that rule, a deterministic template takes
over, so the product never depends on the model being up.
"""

from __future__ import annotations

import json
import re
from datetime import date

from hotel_agent.config import Settings
from hotel_agent.models import ProviderResult, RankedOffer, SearchQuery
from hotel_agent.pricing import inr

_CURRENCY_RE = re.compile(r"(?:₹|\bRs\.?|\bINR)\s*([\d,]+)", re.I)


def _fmt_date(d: date) -> str:
    return d.strftime("%d %b %Y")


def _payload(ranked: list[RankedOffer]) -> list[dict]:
    rows = []
    for item in ranked:
        c = item.cluster
        rows.append(
            {
                "rank": item.rank,
                "name": c.name,
                "area": c.area,
                "stars": c.stars,
                "guest_rating": c.guest_rating,
                "review_count": c.review_count,
                "property_type": c.property_type,
                "price_per_night_inr_tax_inclusive": int(c.best.price_per_night),
                "price_total_inr": int(c.best.price_total),
                "cheapest_on": c.best.provider,
                "all_sites": c.sites,
                "saving_vs_priciest_inr_per_night": int(c.price_spread),
                "free_cancellation": c.best.free_cancellation,
                "meal_plan": c.best.meal_plan,
                "url": c.best.url,
                "score": item.score,
                "reasons": item.reasons,
            }
        )
    return rows


def _allowed_amounts(ranked: list[RankedOffer], query: SearchQuery) -> set[int]:
    allowed: set[int] = set()
    for item in ranked:
        c = item.cluster
        allowed |= {int(c.best.price_per_night), int(c.best.price_total), int(c.price_spread)}
        allowed |= {int(o.price_per_night) for o in c.offers}
    if query.max_price_per_night:
        allowed.add(int(query.max_price_per_night))
    return allowed


def price_grounded(answer: str, ranked: list[RankedOffer], query: SearchQuery) -> bool:
    """True when every explicit ₹ amount in the answer came from the data."""
    allowed = _allowed_amounts(ranked, query)
    for raw in _CURRENCY_RE.findall(answer):
        value = int(raw.replace(",", ""))
        if value not in allowed:
            return False
    return True


def _empty_narrative(query: SearchQuery, provider_results: list[ProviderResult]) -> str:
    failures = [f"- {r.provider}: {r.error}" for r in provider_results if r.error]
    lines = [
        f"## No stays matched {query.location} for {_fmt_date(query.checkin)} - {_fmt_date(query.checkout)}",
        "",
        "Try widening the budget, lowering the rating filter, or including more property types.",
    ]
    if failures:
        lines += ["", "Sites that could not be checked:", *failures]
    return "\n".join(lines)


def template_narrative(
    query: SearchQuery, ranked: list[RankedOffer], provider_results: list[ProviderResult]
) -> str:
    if not ranked:
        return _empty_narrative(query, provider_results)

    nights = query.nights
    guests = f"{query.adults} adult{'s' if query.adults != 1 else ''}"
    if query.children:
        guests += f" + {query.children} child{'ren' if query.children != 1 else ''}"

    lines = [
        f"## Top {len(ranked)} stays in {query.location}",
        f"*{_fmt_date(query.checkin)} - {_fmt_date(query.checkout)} "
        f"({nights} night{'s' if nights != 1 else ''}), {guests}, {query.rooms} room"
        f"{'s' if query.rooms != 1 else ''}*",
        "",
        "Prices are tax-inclusive, per night, for the whole stay. Cheapest verified site is shown.",
        "",
        "| # | Stay | Area | Rs/night | Rating | Cheapest on | Saving |",
        "|---|------|------|---------:|--------|-------------|-------:|",
    ]
    for item in ranked:
        c = item.cluster
        rating = f"{c.guest_rating:g}/5" if c.guest_rating else "-"
        saving = f"Rs {inr(c.price_spread)}" if c.price_spread > 0 else "-"
        lines.append(
            f"| {item.rank} | [{c.name}]({c.best.url}) | {c.area or '-'} | "
            f"Rs {inr(c.best.price_per_night)} | {rating} | {c.best.provider.title()} | {saving} |"
        )

    lines += ["", f"### Why these {len(ranked)}", ""]
    for item in ranked:
        c = item.cluster
        reasons = "; ".join(item.reasons) or "Balanced price and quality"
        lines.append(
            f"**{item.rank}. {c.name}** - Rs {inr(c.best.price_per_night)}/night "
            f"(*{c.best.provider.title()}*, total Rs {inr(c.best.price_total)} for {nights} "
            f"night{'s' if nights != 1 else ''}). {reasons}. "
            f"[Open listing]({c.best.url})"
        )
        lines.append("")

    cheapest = min(ranked, key=lambda r: r.cluster.best.price_per_night)
    priciest = max(ranked, key=lambda r: r.cluster.best.price_per_night)
    lines.append(
        f"**Range:** Rs {inr(cheapest.cluster.best.price_per_night)} - "
        f"Rs {inr(priciest.cluster.best.price_per_night)} per night. "
        f"Cheapest pick is {cheapest.cluster.name}."
    )

    checked = ", ".join(sorted({r.provider.title() for r in provider_results if not r.error})) or "no sites"
    lines += ["", f"Compared across {checked}.", ""]
    failures = [f"- {r.provider}: {r.error}" for r in provider_results if r.error]
    if failures:
        lines += ["Live data unavailable for:", *failures, ""]
    lines.append(
        "*Prices change frequently and are cached briefly. Confirm the final amount, taxes and "
        "cancellation terms on the booking page before paying.*"
    )
    return "\n".join(lines)


def _content_text(content: object) -> str:
    """Gemini can return a string or a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(part for part in parts if part)
    return str(content)


def run_narrate(
    query: SearchQuery,
    ranked: list[RankedOffer],
    provider_results: list[ProviderResult],
    settings: Settings,
) -> tuple[str, bool]:
    fallback = template_narrative(query, ranked, provider_results)
    if not ranked or not settings.llm_ready:
        return fallback, False

    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError:
        return fallback, False

    system = (
        "You are a hotel price analyst. You are given ranked hotel data as JSON. "
        "Write a short markdown answer with: a comparison table of exactly the listed "
        "options, then one sentence per option explaining the trade-off, then 2-3 caveats. "
        "Use ONLY numbers, ratings, names and links present in the JSON. "
        "Never invent a property, a price, a rating or a URL. "
        f"The stay is {query.nights} nights for {query.guests} guests in {query.location}. "
        "Quote prices as 'Rs X/night (tax inclusive)'."
    )
    human = json.dumps(
        {
            "query": query.model_dump(mode="json"),
            "ranked": _payload(ranked),
            "provider_errors": [
                {"provider": r.provider, "error": r.error} for r in provider_results if r.error
            ],
        },
        ensure_ascii=False,
    )

    for model in settings.model_candidates:
        try:
            llm = ChatGoogleGenerativeAI(
                model=model,
                google_api_key=settings.gemini_api_key,
                temperature=0.2,
                timeout=25,
                max_retries=1,
            )
            message = llm.invoke([SystemMessage(content=system), HumanMessage(content=human)])
            text = _content_text(message.content)
            if text and price_grounded(text, ranked, query):
                return text, True
        except Exception:  # noqa: BLE001 - try the next model, then the template
            continue
    return fallback, False
