"""Domain models shared by every phase. Money is Decimal everywhere."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

PropertyType = Literal["hotel", "homestay", "resort", "villa", "apartment"]


class SearchQuery(BaseModel):
    location: str
    checkin: date
    checkout: date
    adults: int = 2
    children: int = 0
    rooms: int = 1
    currency: str = "INR"
    max_price_per_night: Decimal | None = None
    min_rating: float | None = None
    area: str | None = None  # optional locality hint, e.g. "Candolim"
    property_types: list[PropertyType] = Field(
        default_factory=lambda: ["hotel", "homestay", "resort", "villa"]
    )
    sort: Literal["best", "cheapest", "rating"] = "best"

    @model_validator(mode="after")
    def _sanity(self) -> SearchQuery:
        if self.checkout <= self.checkin:
            raise ValueError("checkout must be after checkin")
        nights = (self.checkout - self.checkin).days
        if nights > 30:
            raise ValueError("stays longer than 30 nights are not supported")
        if not 1 <= self.adults <= 12:
            raise ValueError("adults must be between 1 and 12")
        if not 1 <= self.rooms <= 6:
            raise ValueError("rooms must be between 1 and 6")
        if self.currency.upper() != "INR":
            raise ValueError("only INR is supported until an FX table is configured")
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def nights(self) -> int:
        return (self.checkout - self.checkin).days

    @computed_field  # type: ignore[prop-decorator]
    @property
    def guests(self) -> int:
        return self.adults + self.children


class HotelOffer(BaseModel):
    provider: str
    name: str
    city: str
    area: str | None = None
    stars: float | None = None
    guest_rating: float | None = None
    review_count: int | None = None
    price_per_night: Decimal
    price_total: Decimal
    taxes: Decimal | None = None
    currency: str = "INR"
    room_type: str | None = None
    meal_plan: str | None = None
    free_cancellation: bool = False
    property_type: PropertyType = "hotel"
    url: str
    image: str | None = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw: dict = Field(default_factory=dict, exclude=True, repr=False)


class ProviderResult(BaseModel):
    provider: str
    offers: list[HotelOffer] = Field(default_factory=list)
    error: str | None = None
    latency_ms: int = 0
    raw_count: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ok(self) -> bool:
        return self.error is None


class Cluster(BaseModel):
    """The same property seen on multiple sites, priced against each other."""

    key: str
    name: str
    city: str
    area: str | None = None
    stars: float | None = None
    guest_rating: float | None = None
    review_count: int | None = None
    property_type: PropertyType = "hotel"
    best: HotelOffer
    offers: list[HotelOffer]
    sites: list[str] = Field(default_factory=list)
    price_spread: Decimal = Decimal(0)  # cheapest vs priciest site (per night)
    image: str | None = None


class RankedOffer(BaseModel):
    rank: int
    cluster: Cluster
    score: float
    price_score: float
    quality_score: float
    review_score: float
    location_score: float
    flexibility_score: float
    deal_score: float
    reasons: list[str] = Field(default_factory=list)


class PhaseTiming(BaseModel):
    phase: str
    ms: int
    detail: str = ""


class ComparisonResult(BaseModel):
    query: SearchQuery
    ranked: list[RankedOffer]
    narrative: str
    provider_results: list[ProviderResult]
    timings: list[PhaseTiming]
    notes: list[str] = Field(default_factory=list)
    mode: str = "mock"
    llm_used: bool = False
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def top(self) -> list[RankedOffer]:
        return self.ranked
