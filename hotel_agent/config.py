"""Central configuration. Reads .env, optional config.yaml for ranking weights."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "data" / "fixtures"
PACKS = Path(__file__).resolve().parent / "providers" / "packs"
CACHE_DIR = ROOT / ".cache"

PLACEHOLDER_KEYS = {"", "your_gemini_api_key_here", "changeme"}


class RankWeights(BaseModel):
    """Weights for the ranking score. Must sum to ~1.0."""

    price: float = 0.40
    quality: float = 0.30
    reviews: float = 0.10
    location: float = 0.05
    flexibility: float = 0.10
    deal: float = 0.05

    @field_validator("price", "quality", "reviews", "location", "flexibility", "deal")
    @classmethod
    def _non_negative(cls, v: float) -> float:
        if v < 0:
            raise ValueError("weights must be non-negative")
        return v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    gemini_fallback_models: str = "gemini-3.5-flash,gemini-3.5-flash-lite"

    hotel_agent_mode: Literal["mock", "live"] = "mock"
    live_provider: Literal["gemini", "goibibo"] = "gemini"
    live_search_grounding: bool = True
    goibibo_live: bool = False

    browser_headless: bool = True
    browser_concurrency: int = 1
    browser_min_delay_ms: int = 9000
    browser_timeout_ms: int = 45000
    browser_profile_dir: Path = ROOT / "browser_profile"

    cache_ttl_min: int = 15

    top_n: int = 5
    cluster_threshold: int = 88
    max_per_star_bucket: int = 2

    weights: RankWeights = Field(default_factory=RankWeights)

    @field_validator("gemini_model")
    @classmethod
    def _strip_model(cls, v: str) -> str:
        return v.strip()

    @property
    def llm_ready(self) -> bool:
        return self.gemini_api_key.strip().lower() not in PLACEHOLDER_KEYS

    @property
    def model_candidates(self) -> list[str]:
        """Configured model first, then fallbacks (Gemini models 503 under load)."""
        models = [self.gemini_model]
        models += [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]
        seen: list[str] = []
        for model in models:
            if model not in seen:
                seen.append(model)
        return seen


def load_weights() -> RankWeights:
    """config.yaml overrides the default weights when present."""
    path = ROOT / "config.yaml"
    if not path.exists():
        return RankWeights()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return RankWeights(**raw.get("weights", {}))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    return settings.model_copy(update={"weights": load_weights()})
