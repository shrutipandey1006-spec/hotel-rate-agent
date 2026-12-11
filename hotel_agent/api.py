"""FastAPI service. Same pipeline as the UI and CLI."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, model_validator

from hotel_agent import __version__
from hotel_agent.config import get_settings
from hotel_agent.models import ComparisonResult, SearchQuery
from hotel_agent.pipeline import compare_async
from hotel_agent.providers.mock import available_cities

app = FastAPI(
    title="Hotel Rate Agent",
    version=__version__,
    description="Compares hotel and homestay prices across booking sites and returns a top 5.",
)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


class CompareRequest(BaseModel):
    request: str | None = None
    query: SearchQuery | None = None
    mode: Literal["mock", "live"] | None = None

    @model_validator(mode="after")
    def _one_input(self) -> CompareRequest:
        if (self.request is None) == (self.query is None):
            raise ValueError("provide exactly one of 'request' (text) or 'query' (structured)")
        return self


@app.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "version": __version__,
        "mode": settings.hotel_agent_mode,
        "llm_ready": settings.llm_ready,
        "model": settings.gemini_model,
        "live_provider": settings.live_provider,
        "live_ready": (
            settings.llm_ready if settings.live_provider == "gemini" else settings.goibibo_live
        ),
        "demo_cities": available_cities(),
    }


@app.post("/compare", response_model=ComparisonResult)
async def compare(payload: CompareRequest) -> ComparisonResult:
    try:
        return await compare_async(
            request=payload.request, query=payload.query, mode=payload.mode
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
