from __future__ import annotations

import asyncio

from hotel_agent.config import Settings
from hotel_agent.graph import run_agent
from hotel_agent.models import SearchQuery
from hotel_agent.pipeline import compare


def test_phases_run_in_order(settings: Settings, goa_query: SearchQuery):
    result = compare(query=goa_query, settings=settings, mode="mock")
    assert [t.phase for t in result.timings] == [
        "intake",
        "discover",
        "normalize",
        "cluster",
        "rank",
        "narrate",
    ]
    assert all(t.ms >= 0 for t in result.timings)


def test_top_five_with_demo_data(settings: Settings, goa_query: SearchQuery):
    result = compare(query=goa_query, settings=settings, mode="mock")
    assert len(result.ranked) == 5
    assert result.mode == "mock"
    assert result.llm_used is False
    assert all(r.ok for r in result.provider_results)
    assert "Top 5 stays in Goa" in result.narrative
    assert all(item.cluster.best.url.startswith("http") for item in result.ranked)


def test_ranking_is_deterministic(settings: Settings, goa_query: SearchQuery):
    first = compare(query=goa_query, settings=settings, mode="mock")
    second = compare(query=goa_query, settings=settings, mode="mock")
    assert [r.cluster.name for r in first.ranked] == [r.cluster.name for r in second.ranked]
    assert first.narrative == second.narrative


def test_cheapest_first_and_budget_respected(settings: Settings, goa_query: SearchQuery):
    query = goa_query.model_copy(update={"max_price_per_night": 6000, "sort": "cheapest"})
    result = compare(query=query, settings=settings, mode="mock")
    assert result.ranked
    prices = [r.cluster.best.price_per_night for r in result.ranked]
    assert prices == sorted(prices)
    assert all(p <= 6000 for p in prices)


def test_no_results_is_handled(settings: Settings, goa_query: SearchQuery):
    query = goa_query.model_copy(update={"min_rating": 4.99, "max_price_per_night": 700})
    result = compare(query=query, settings=settings, mode="mock")
    assert result.ranked == []
    assert "No stays matched" in result.narrative


def test_unknown_city_reports_provider_errors(settings: Settings):
    query = SearchQuery(
        location="Atlantis",
        checkin=goa_query_dates()[0],
        checkout=goa_query_dates()[1],
    )
    result = compare(query=query, settings=settings, mode="mock")
    assert result.ranked == []
    assert all(not r.ok for r in result.provider_results)
    assert "no demo data" in result.narrative.lower()


def goa_query_dates():
    from datetime import date

    return date(2026, 12, 20), date(2026, 12, 23)


def test_graph_and_sequential_agree(settings: Settings, goa_query: SearchQuery):
    graph_result = asyncio.run(run_agent(query=goa_query, settings=settings, mode="mock", use_graph=True))
    plain_result = asyncio.run(
        run_agent(query=goa_query, settings=settings, mode="mock", use_graph=False)
    )
    assert [r.cluster.name for r in graph_result.ranked] == [
        r.cluster.name for r in plain_result.ranked
    ]


def test_phase_callback_fires(settings: Settings, goa_query: SearchQuery):
    seen: list[str] = []
    compare(query=goa_query, settings=settings, mode="mock", on_phase=lambda t: seen.append(t.phase))
    assert seen == ["intake", "discover", "normalize", "cluster", "rank", "narrate"]
