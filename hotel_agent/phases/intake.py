"""Phase 0 - intake: turn a plain-English request into a validated SearchQuery.

The LLM is used when a real Gemini key is configured. The regex parser is the
fallback and the safety net: it is deterministic, offline and unit-tested.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta

from hotel_agent.config import Settings
from hotel_agent.models import SearchQuery
from hotel_agent.providers.mock import available_cities

CITIES = sorted(
    set(available_cities())
    | {
        "Delhi", "Mumbai", "Pune", "Bengaluru", "Bangalore", "Chennai", "Hyderabad",
        "Kolkata", "Udaipur", "Jaipur", "Shimla", "Rishikesh", "Varanasi", "Kochi",
        "Munnar", "Ooty", "Darjeeling", "Andaman", "Lonavala", "Mahabaleshwar",
        "Mussoorie", "Nainital", "Coorg", "Pondicherry", "Alibaug",
    }
)

_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
    )
}

_LOCATION_RE = re.compile(
    r"\b(?:in|at|near|to)\s+([a-z][a-z\s]{1,25}?)(?=(?:\s+for\b|\s+from\b|\s+under\b|\s+below\b"
    r"|\s+between\b|\s+on\b|\s+with\b|[,\n.]|$))",
    re.I,
)
_NIGHTS_RE = re.compile(r"(\d+)\s*(?:night|nights|n\b)", re.I)
_ADULTS_RE = re.compile(r"(\d+)\s*(?:adult|adults|people|person|guests|pax)\b", re.I)
_CHILDREN_RE = re.compile(r"(\d+)\s*(?:child|children|kids)\b", re.I)
_BUDGET_RE = re.compile(r"(?:under|below|max|upto|up\s*to|budget(?:\s*of)?)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)", re.I)
_RATING_RE = re.compile(r"(?:rating|rated)\s*(?:above|over|min(?:imum)?|at\s*least)?\s*(\d(?:\.\d)?)", re.I)
_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_RE = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b")
_TEXT_DATE_RE = re.compile(r"\b(\d{1,2})\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*(\d{4})?", re.I)
_TEXT_DATE_REV_RE = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?!\d)(?:st|nd|rd|th)?\s*,?\s*(\d{4})?\b",
    re.I,
)


def _year(value: str | None, today: date) -> int:
    if not value:
        return today.year
    year = int(value)
    return year + 2000 if year < 100 else year


def _safe_date(y: int, m: int, d: int, today: date) -> date | None:
    try:
        parsed = date(y, m, d)
    except ValueError:
        return None
    if parsed < today:
        try:
            parsed = date(y + 1, m, d)
        except ValueError:
            return parsed
    return parsed


def extract_dates(text: str, today: date) -> list[date]:
    found: list[tuple[int, date]] = []
    for m in _ISO_RE.finditer(text):
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)), today)
        if d:
            found.append((m.start(), d))
    for m in _DMY_RE.finditer(text):
        d = _safe_date(_year(m.group(3), today), int(m.group(2)), int(m.group(1)), today)
        if d:
            found.append((m.start(), d))
    for m in _TEXT_DATE_RE.finditer(text):
        d = _safe_date(_year(m.group(3), today), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)), today)
        if d:
            found.append((m.start(), d))
    for m in _TEXT_DATE_REV_RE.finditer(text):
        d = _safe_date(_year(m.group(3), today), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)), today)
        if d:
            found.append((m.start(), d))
    ordered = [d for _, d in sorted(found, key=lambda item: item[0])]
    unique: list[date] = []
    for d in ordered:
        if d not in unique:
            unique.append(d)
    return unique


def extract_location(text: str) -> str | None:
    lower = text.lower()
    for city in sorted(CITIES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(city.lower())}\b", lower):
            return city
    match = _LOCATION_RE.search(text)
    if match:
        candidate = match.group(1).strip(" .,'\"")
        if 2 <= len(candidate) <= 30:
            return candidate.title()
    return None


def _property_types(text: str) -> list[str]:
    lower = text.lower()
    picked = [t for t in ("homestay", "villa", "resort", "apartment") if t in lower]
    if "hotel" in lower:
        picked.append("hotel")
    return picked or ["hotel", "homestay", "resort", "villa"]


def parse_request(text: str, today: date | None = None) -> tuple[SearchQuery, list[str]]:
    today = today or date.today()
    notes: list[str] = []

    location = extract_location(text)
    if not location:
        location = "Goa"
        notes.append("No location understood - defaulted to Goa.")

    dates = extract_dates(text, today)
    nights_match = _NIGHTS_RE.search(text)
    nights = int(nights_match.group(1)) if nights_match else None

    if len(dates) >= 2:
        checkin, checkout = dates[0], dates[1]
    elif len(dates) == 1:
        checkin = dates[0]
        checkout = checkin + timedelta(days=nights or 2)
        if not nights:
            notes.append("Only one date given - assumed a 2-night stay.")
    else:
        checkin = today + timedelta(days=14)
        checkout = checkin + timedelta(days=nights or 2)
        notes.append(
            f"No dates understood - used {checkin:%d %b} to {checkout:%d %b} ({nights or 2} nights)."
        )
    if checkout <= checkin:
        checkout = checkin + timedelta(days=nights or 1)

    adults_match = _ADULTS_RE.search(text)
    children_match = _CHILDREN_RE.search(text)
    budget_match = _BUDGET_RE.search(text)
    rating_match = _RATING_RE.search(text)

    query = SearchQuery(
        location=location,
        checkin=checkin,
        checkout=checkout,
        adults=int(adults_match.group(1)) if adults_match else 2,
        children=int(children_match.group(1)) if children_match else 0,
        max_price_per_night=int(budget_match.group(1).replace(",", "")) if budget_match else None,
        min_rating=float(rating_match.group(1)) if rating_match else None,
        property_types=_property_types(text),  # type: ignore[arg-type]
        sort="cheapest" if re.search(r"cheap|budget|affordable", text, re.I) else "best",
    )
    if query.max_price_per_night:
        notes.append(f"Budget cap applied: under Rs {query.max_price_per_night:,}/night.")
    return query, notes


def llm_parse(text: str, settings: Settings, today: date | None = None) -> SearchQuery | None:
    """Use Gemini structured output. Returns None when unavailable or invalid."""
    if not settings.llm_ready:
        return None
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError:
        return None

    today = today or date.today()
    prompt = (
        "Extract a hotel search from the user request. Today is "
        f"{today.isoformat()}. If dates are missing use {today + timedelta(days=14)} "
        "for checkin and a 2-night stay. Use INR. Return only the structured object.\n"
        f"Request: {text}"
    )
    for model in settings.model_candidates:
        try:
            llm = ChatGoogleGenerativeAI(
                model=model,
                google_api_key=settings.gemini_api_key,
                temperature=0,
                timeout=20,
                max_retries=1,
            )
            parsed = llm.with_structured_output(SearchQuery).invoke(prompt)
            if isinstance(parsed, SearchQuery):
                return parsed
        except Exception:  # noqa: BLE001 - try the next model, then the regex parser
            continue
    return None


def run_intake(
    request: str | None, settings: Settings, query: SearchQuery | None = None
) -> tuple[SearchQuery, list[str]]:
    if query is not None:
        return query, []
    if not request:
        raise ValueError("either a natural-language request or a structured query is required")

    # Fast path: the regex parser is instant. Only ask Gemini when the request is
    # ambiguous (no location, or no dates/nights), which keeps latency and cost down.
    parsed, notes = parse_request(request)
    confident = extract_location(request) is not None and (
        extract_dates(request, date.today()) or _NIGHTS_RE.search(request)
    )
    if confident:
        return parsed, notes

    llm_query = llm_parse(request, settings)
    if llm_query is not None:
        return llm_query, notes + ["Ambiguous request interpreted by Gemini."]
    return parsed, notes
