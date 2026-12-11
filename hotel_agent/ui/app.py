"""Streamlit UI: form -> phase-wise run -> top 5 comparison."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from hotel_agent.config import get_settings
from hotel_agent.models import ComparisonResult, SearchQuery
from hotel_agent.pipeline import compare
from hotel_agent.pricing import inr
from hotel_agent.providers.mock import available_cities

PROPERTY_TYPES = ["hotel", "homestay", "resort", "villa"]

# Streamlit Community Cloud has no .env file: values land in st.secrets instead.
# Copy them into the environment before pydantic-settings reads it.
_SECRET_ENV_KEYS = (
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_FALLBACK_MODELS",
    "HOTEL_AGENT_MODE",
    "LIVE_PROVIDER",
    "LIVE_SEARCH_GROUNDING",
    "GOIBIBO_LIVE",
    "BROWSER_MIN_DELAY_MS",
    "TOP_N",
)


def _bridge_secrets() -> None:
    import os

    try:
        secrets = dict(st.secrets)
    except Exception:  # noqa: BLE001 - no secrets.toml locally, that is fine
        return
    for key in _SECRET_ENV_KEYS:
        value = secrets.get(key)
        if value is not None and not os.getenv(key):
            os.environ[key] = str(value)


def _sidebar(settings) -> dict | None:
    with st.sidebar:
        st.header("Search")
        cities = available_cities()
        location = st.selectbox("Destination", cities + ["Other (live search)"])
        if location.startswith("Other"):
            location = st.text_input("City name", "Goa")
        col1, col2 = st.columns(2)
        checkin = col1.date_input("Check-in", date.today() + timedelta(days=14))
        checkout = col2.date_input("Check-out", date.today() + timedelta(days=16))

        col3, col4, col5 = st.columns(3)
        adults = col3.number_input("Adults", 1, 12, 2)
        children = col4.number_input("Children", 0, 6, 0)
        rooms = col5.number_input("Rooms", 1, 6, 1)

        property_types = st.multiselect("Property types", PROPERTY_TYPES, default=PROPERTY_TYPES)
        max_price = st.number_input("Max Rs / night (0 = any)", 0, 200_000, 0, step=500)
        min_rating = st.slider("Minimum rating", 0.0, 5.0, 0.0, 0.1)
        sort = st.selectbox("Sort by", ["best", "cheapest", "rating"])
        mode = st.radio(
            "Data source",
            ["Demo data (mock)", "Live web search (Gemini)"],
            help="Mock uses bundled fixtures: instant, deterministic, used by tests. "
            "Live asks Gemini to search the web for current prices and booking links: "
            "real data, slower, and limited by your Gemini quota. If the search tool's "
            "quota is exhausted, it reads live KAYAK/Booking city pages instead.",
        )

        submitted = st.button(
            "Compare prices", type="primary", use_container_width=True
        )
        st.caption(
            f"mode={settings.hotel_agent_mode} · llm={'ready' if settings.llm_ready else 'fallback'}"
        )
        if not settings.llm_ready:
            st.info(
                "Gemini key is a placeholder in `.env`. The write-up uses the deterministic "
                "template; paste a real key to switch to Gemini.",
                icon="ℹ️",
            )

    if not submitted:
        return None
    return {
        "location": location.strip() or "Goa",
        "checkin": checkin,
        "checkout": checkout,
        "adults": int(adults),
        "children": int(children),
        "rooms": int(rooms),
        "property_types": property_types or PROPERTY_TYPES,
        "max_price": int(max_price) or None,
        "min_rating": min_rating or None,
        "sort": sort,
        "mode": "live" if mode.startswith("Live") else "mock",
    }


def _phase_status(timing) -> str:
    icons = {
        "intake": "🧭",
        "discover": "🌐",
        "normalize": "🧮",
        "cluster": "🧩",
        "rank": "🏆",
        "narrate": "✍️",
    }
    return f"{icons.get(timing.phase, '•')} **{timing.phase}** · {timing.ms} ms · {timing.detail}"


def _render_cards(result: ComparisonResult) -> None:
    ranked = result.ranked
    if not ranked:
        st.warning("No stays matched those filters.")
        return

    prices = [r.cluster.best.price_per_night for r in ranked]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Options", len(ranked))
    c2.metric("Cheapest / night", f"Rs {inr(min(prices))}")
    c3.metric("Priciest / night", f"Rs {inr(max(prices))}")
    c4.metric("Best saving found", f"Rs {inr(max(r.cluster.price_spread for r in ranked))}")

    st.subheader("Top picks")
    for item in ranked:
        cluster = item.cluster
        with st.container(border=True):
            left, middle, right = st.columns([1, 3, 2])
            with left:
                if cluster.image:
                    st.image(cluster.image, use_container_width=True)
            with middle:
                st.markdown(f"**#{item.rank} · {cluster.name}**")
                meta = []
                if cluster.stars:
                    meta.append(f"{cluster.stars:g}★ {cluster.property_type}")
                if cluster.area:
                    meta.append(cluster.area)
                if cluster.guest_rating:
                    reviews = f" ({cluster.review_count:,})" if cluster.review_count else ""
                    meta.append(f"{cluster.guest_rating:g}/5{reviews}")
                st.caption(" · ".join(meta))
                st.markdown(" · ".join(f"✓ {reason}" for reason in item.reasons))
            with right:
                st.markdown(f"### Rs {inr(cluster.best.price_per_night)}")
                st.caption(
                    f"per night, tax inclusive · Rs {inr(cluster.best.price_total)} total "
                    f"for {result.query.nights} night(s)"
                )
                st.caption(f"Cheapest: **{cluster.best.provider.title()}**")
                if cluster.price_spread > 0:
                    st.caption(f"Save Rs {inr(cluster.price_spread)}/night vs priciest site")
                st.link_button("Open listing", cluster.best.url, use_container_width=True)
                st.progress(min(1.0, max(0.0, item.score)), text=f"match score {item.score:.2f}")


def _render_details(result: ComparisonResult) -> None:
    with st.expander("Full comparison table"):
        rows = []
        for item in result.ranked:
            c = item.cluster
            rows.append(
                {
                    "Rank": item.rank,
                    "Property": c.name,
                    "Type": c.property_type,
                    "Area": c.area,
                    "₹/night": int(c.best.price_per_night),
                    "Total": int(c.best.price_total),
                    "Rating": c.guest_rating,
                    "Reviews": c.review_count,
                    "Cheapest site": c.best.provider,
                    "Sites checked": ", ".join(c.sites),
                    "Saving/night": int(c.price_spread),
                    "Free cancel": c.best.free_cancellation,
                }
            )
        st.dataframe(rows, use_container_width=True, hide_index=True)

    with st.expander("Phase timings & provider health"):
        st.dataframe(
            [t.model_dump() for t in result.timings], use_container_width=True, hide_index=True
        )
        st.dataframe(
            [
                {
                    "Provider": r.provider,
                    "Offers": len(r.offers),
                    "Latency (ms)": r.latency_ms,
                    "Error": r.error or "",
                }
                for r in result.provider_results
            ],
            use_container_width=True,
            hide_index=True,
        )
        if result.notes:
            st.markdown("**Notes**")
            for note in result.notes:
                st.write(f"- {note}")

    st.download_button(
        "Download result JSON",
        data=result.model_dump_json(indent=2),
        file_name="hotel_comparison.json",
        mime="application/json",
    )


def main() -> None:
    st.set_page_config(page_title="Hotel Rate Agent", page_icon="🏨", layout="wide")
    _bridge_secrets()
    settings = get_settings()

    st.title("🏨 Hotel Rate Agent")
    st.caption(
        "Phased LangChain agent: understand request → search sites → normalise → dedupe → "
        "rank → top 5 write-up."
    )

    form = _sidebar(settings)
    if form is None:
        st.markdown(
            """
#### How it works

| Phase | What happens |
|---|---|
| 1. Intake | Plain-English request or the form becomes a validated search |
| 2. Discover | Sites searched in parallel; a blocked or quota-limited source becomes a reported error |
| 3. Normalise | Every price becomes tax-inclusive per night, INR, outliers trimmed |
| 4. Cluster | The same property across sites is recognised and priced against itself |
| 5. Rank | Price 40%, rating 30%, reviews 10%, flexibility 10%, deal 5% + diversity guard |
| 6. Narrate | Gemini writes the comparison from the ranked JSON only (grounded) |

Pick a destination in the sidebar and press **Compare prices**.
            """
        )
        return

    try:
        query = SearchQuery(
            location=form["location"],
            checkin=form["checkin"],
            checkout=form["checkout"],
            adults=form["adults"],
            children=form["children"],
            rooms=form["rooms"],
            property_types=form["property_types"],
            max_price_per_night=form["max_price"],
            min_rating=form["min_rating"],
            sort=form["sort"],
        )
    except ValueError as exc:
        st.error(f"Check the form: {exc}")
        return

    run_settings = settings
    if form["mode"] == "live":
        if settings.live_provider == "gemini" and not settings.llm_ready:
            st.error(
                "Live search needs a Gemini API key. Add `GEMINI_API_KEY` to "
                "`.streamlit/secrets.toml` (or your environment) and reload.",
                icon="🔑",
            )
            return
        run_settings = settings.model_copy(update={"hotel_agent_mode": "live"})
        st.warning(
            "Live mode asks Gemini (Google Search grounding) for current prices and "
            "listing links across booking sites. If the search-tool quota is exhausted, "
            "it reads live KAYAK/Booking city pages instead (their 'from' rates). Data is "
            "real but as-reported: always confirm the final amount on the booking page.",
            icon="⚠️",
        )

    with st.status("Running the agent…", expanded=True) as status:
        lines: list[str] = []

        def on_phase(timing) -> None:
            lines.append(_phase_status(timing))
            status.markdown("\n\n".join(lines))

        try:
            result = compare(query=query, settings=run_settings, mode=form["mode"], on_phase=on_phase)
        except Exception as exc:  # noqa: BLE001 - show the failure, keep the app alive
            status.update(label="Run failed", state="error")
            st.exception(exc)
            return
        status.update(
            label=f"Done in {sum(t.ms for t in result.timings)} ms · "
            f"{len(result.ranked)} options · {result.mode} mode",
            state="complete",
            expanded=False,
        )

    _render_cards(result)
    st.divider()
    st.subheader("Recommendation")
    st.markdown(result.narrative)
    st.caption(
        f"{'Gemini' if result.llm_used else 'Deterministic template'} write-up · "
        f"generated {result.generated_at:%d %b %Y %H:%M UTC}"
    )
    _render_details(result)


if __name__ == "__main__":
    main()
