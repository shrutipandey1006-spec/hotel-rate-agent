"""LLM-judged evaluation of the final answer (DeepEval + Gemini judge).

Skipped automatically when the configured Gemini key is a placeholder, so the
normal test suite never depends on a paid model. Run explicitly with:

    pytest -m eval -q

Gate: the answer must stay grounded in the ranked JSON (no invented prices),
be relevant, and present exactly the shortlisted options.
"""

from __future__ import annotations

import json
import os
import time

import pytest

from hotel_agent.config import PLACEHOLDER_KEYS, Settings
from hotel_agent.models import SearchQuery
from hotel_agent.phases.narrate import _payload, price_grounded
from hotel_agent.pipeline import compare

pytestmark = pytest.mark.eval

pytest.importorskip("deepeval")

from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, GEval  # noqa: E402
from deepeval.models import GeminiModel  # noqa: E402
from deepeval.test_case import LLMTestCase, LLMTestCaseParams  # noqa: E402


def _key(settings: Settings) -> str:
    key = os.getenv("GEMINI_API_KEY") or settings.gemini_api_key
    if key.strip().lower() in PLACEHOLDER_KEYS:
        pytest.skip("no real GEMINI_API_KEY configured")
    return key


def _judge(settings: Settings) -> GeminiModel:
    # Separate model from the agent's so the two do not share one 5 req/min quota.
    model = os.getenv("DEEPEVAL_JUDGE_MODEL", "gemini-3.5-flash-lite")
    return GeminiModel(model=model, api_key=_key(settings))


def _measure(metric, case: LLMTestCase) -> None:
    """Free-tier Gemini allows 5 requests/minute, so back off instead of failing."""
    for attempt in range(4):
        try:
            metric.measure(case)
            return
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if ("429" in message or "RESOURCE_EXHAUSTED" in message) and attempt < 3:
                time.sleep(45)
                continue
            raise


def test_answer_is_relevant_faithful_and_complete(settings: Settings):
    live = settings.model_copy(update={"gemini_api_key": _key(settings)})
    query = SearchQuery(
        location="Goa",
        checkin=__import__("datetime").date(2026, 12, 20),
        checkout=__import__("datetime").date(2026, 12, 23),
        adults=2,
    )
    result = compare(query=query, settings=live, mode="mock")
    assert result.ranked, "pipeline should return a shortlist from demo data"
    assert result.llm_used, "expected Gemini to write the answer in eval mode"

    context = json.dumps(
        {
            "query": query.model_dump(mode="json"),
            "ranked": _payload(result.ranked),
        },
        ensure_ascii=False,
    )
    case = LLMTestCase(
        input=f"Compare hotels and homestays in Goa for 2 adults, 20-23 Dec 2026",
        actual_output=result.narrative,
        retrieval_context=[context],
    )

    # Deterministic guarantee: no invented rupee amounts.
    assert price_grounded(result.narrative, result.ranked, query)

    judge = _judge(settings)
    metrics = [
        AnswerRelevancyMetric(threshold=0.7, model=judge),
        FaithfulnessMetric(threshold=0.8, model=judge),
        GEval(
            name="ShortlistQuality",
            criteria=(
                "The answer presents the shortlisted hotel options with a per-night price and a "
                "booking link, explains why each was picked, and does not invent properties or prices."
            ),
            evaluation_params=[LLMTestCaseParams.INPUT, LLMTestCaseParams.ACTUAL_OUTPUT],
            threshold=0.7,
            model=judge,
        ),
    ]
    for metric in metrics:
        _measure(metric, case)
        print(f"\n[metric] {metric.__class__.__name__} score={getattr(metric, 'score', '?')} "
              f"reason={getattr(metric, 'reason', '')}")
        assert metric.is_successful(), f"{metric.__class__.__name__} failed: {metric.reason}"
