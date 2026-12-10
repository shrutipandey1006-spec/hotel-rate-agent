"""The phase-wise agent as a LangGraph state machine.

    intake -> discover -> normalize -> cluster -> rank -> narrate

Only intake and narrate can call the LLM. The middle phases are deterministic,
which is what makes them cheap, reproducible and testable.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from itertools import pairwise
from typing import Any, TypedDict

from hotel_agent.config import Settings, get_settings
from hotel_agent.models import (
    Cluster,
    ComparisonResult,
    HotelOffer,
    PhaseTiming,
    ProviderResult,
    RankedOffer,
    SearchQuery,
)
from hotel_agent.phases import (
    run_cluster,
    run_discover,
    run_intake,
    run_narrate,
    run_normalize,
    run_rank,
)
from hotel_agent.providers.base import HotelProvider
from hotel_agent.providers.registry import build_providers


class AgentState(TypedDict, total=False):
    request: str
    query: SearchQuery
    provider_results: list[ProviderResult]
    offers: list[HotelOffer]
    clusters: list[Cluster]
    ranked: list[RankedOffer]
    narrative: str
    notes: list[str]
    timings: list[PhaseTiming]
    llm_used: bool


PhaseCallback = Callable[[PhaseTiming], None]


def _with_timing(
    state: AgentState,
    phase: str,
    started: float,
    detail: str = "",
    on_phase: PhaseCallback | None = None,
    **update: Any,
) -> dict:
    timings = list(state.get("timings", []))
    timing = PhaseTiming(phase=phase, ms=int((time.perf_counter() - started) * 1000), detail=detail)
    timings.append(timing)
    if on_phase:
        on_phase(timing)
    return {**update, "timings": timings}


def make_nodes(
    settings: Settings, providers: list[HotelProvider], on_phase: PhaseCallback | None = None
) -> dict[str, Any]:
    async def intake(state: AgentState) -> dict:
        started = time.perf_counter()
        query, notes = run_intake(state.get("request"), settings, state.get("query"))
        detail = f"{query.location}, {query.checkin:%d %b} -> {query.checkout:%d %b}, {query.guests} guests"
        return _with_timing(state, "intake", started, detail, on_phase=on_phase, query=query, notes=notes)

    async def discover(state: AgentState) -> dict:
        started = time.perf_counter()
        results = await run_discover(state["query"], providers, settings)
        offers = [o for r in results for o in r.offers]
        ok = sum(1 for r in results if not r.error)
        detail = f"{len(offers)} offers from {ok}/{len(results)} sites"
        return _with_timing(
            state, "discover", started, detail, on_phase=on_phase, provider_results=results, offers=offers
        )

    async def normalize(state: AgentState) -> dict:
        started = time.perf_counter()
        offers, notes = run_normalize(state.get("offers", []), state["query"])
        merged = list(state.get("notes", [])) + notes
        return _with_timing(
            state, "normalize", started, f"{len(offers)} comparable offers",
            on_phase=on_phase, offers=offers, notes=merged,
        )

    async def cluster(state: AgentState) -> dict:
        started = time.perf_counter()
        clusters = run_cluster(state.get("offers", []), settings)
        detail = f"{len(clusters)} distinct properties"
        return _with_timing(state, "cluster", started, detail, on_phase=on_phase, clusters=clusters)

    async def rank(state: AgentState) -> dict:
        started = time.perf_counter()
        ranked = run_rank(state.get("clusters", []), settings, sort=state["query"].sort)
        cheapest = ranked[0].cluster.best.price_per_night if ranked else 0
        detail = f"shortlist of {len(ranked)}" + (f", from Rs {cheapest:,}/night" if ranked else "")
        return _with_timing(state, "rank", started, detail, on_phase=on_phase, ranked=ranked)

    async def narrate(state: AgentState) -> dict:
        started = time.perf_counter()
        text, used_llm = run_narrate(
            state["query"], state.get("ranked", []), state.get("provider_results", []), settings
        )
        detail = "Gemini write-up" if used_llm else "deterministic write-up"
        return _with_timing(state, "narrate", started, detail, on_phase=on_phase, narrative=text, llm_used=used_llm)

    return {
        "intake": intake,
        "discover": discover,
        "normalize": normalize,
        "cluster": cluster,
        "rank": rank,
        "narrate": narrate,
    }


PHASES = ("intake", "discover", "normalize", "cluster", "rank", "narrate")


def build_graph(
    settings: Settings | None = None,
    providers: list[HotelProvider] | None = None,
    on_phase: PhaseCallback | None = None,
):
    from langgraph.graph import START, StateGraph

    settings = settings or get_settings()
    nodes = make_nodes(settings, providers or build_providers(settings), on_phase)
    graph = StateGraph(AgentState)
    for name in PHASES:
        graph.add_node(name, nodes[name])
    graph.add_edge(START, PHASES[0])
    for left, right in pairwise(PHASES):
        graph.add_edge(left, right)
    return graph.compile()


async def _sequential(
    settings: Settings,
    providers: list[HotelProvider],
    state: AgentState,
    on_phase: PhaseCallback | None = None,
) -> AgentState:
    nodes = make_nodes(settings, providers, on_phase)
    for name in PHASES:
        state.update(await nodes[name](state))  # type: ignore[arg-type]
    return state


async def run_agent(
    request: str | None = None,
    query: SearchQuery | None = None,
    settings: Settings | None = None,
    providers: list[HotelProvider] | None = None,
    mode: str | None = None,
    use_graph: bool = True,
    on_phase: PhaseCallback | None = None,
) -> ComparisonResult:
    settings = settings or get_settings()
    providers = providers or build_providers(settings, mode)  # type: ignore[arg-type]
    initial: AgentState = {"request": request or "", "notes": [], "timings": []}
    if query is not None:
        initial["query"] = query

    state: AgentState
    if use_graph:
        try:
            state = await build_graph(settings, providers, on_phase).ainvoke(initial)
        except ImportError:  # langgraph missing -> same nodes, same order
            state = await _sequential(settings, providers, initial, on_phase)
    else:
        state = await _sequential(settings, providers, initial, on_phase)

    resolved_mode = mode or settings.hotel_agent_mode
    return ComparisonResult(
        query=state["query"],
        ranked=state.get("ranked", []),
        narrative=state.get("narrative", ""),
        provider_results=state.get("provider_results", []),
        timings=state.get("timings", []),
        notes=state.get("notes", []),
        mode=resolved_mode,
        llm_used=bool(state.get("llm_used")),
    )
