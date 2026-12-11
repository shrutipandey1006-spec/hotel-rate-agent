# 🏨 Hotel Rate Agent

A phase-wise **LangChain + LangGraph** agent that compares hotel, homestay and
villa prices across booking sites for a destination and returns a ranked **top 5**
with links, per-night tax-inclusive prices and a short rationale.

Repo: <https://github.com/shrutipandey1006-spec/hotel-rate-agent>

**Live demo:** <https://hotel-rate-agent-ddqx54g9jja4nbydpf2cq8.streamlit.app/>

[![ci](https://github.com/shrutipandey1006-spec/hotel-rate-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/shrutipandey1006-spec/hotel-rate-agent/actions/workflows/ci.yml)

- **Demo path is deterministic** (bundled fixtures, no browser, no API keys) — this is what CI runs.
- **Live path asks Gemini to search the web** for current prices and listing links (Google Search
  grounding). No browser and no Goibibo scrape. If the key has no grounding quota, the provider
  reads live metasearch/SEO pages (KAYAK, then Booking.com) server-side instead — still real data,
  still no browser. KAYAK destinations are resolved from its public sitemap, so no search engine is
  needed.
- **Gemini writes the summary** when a key is configured, and a deterministic template takes over otherwise. Every rupee amount it writes is checked against the ranked data.
- The old **Goibibo/Playwright scraper is still available** with `LIVE_PROVIDER=goibibo`.

```
intake -> discover -> normalize -> cluster -> rank -> narrate
  LLM       HTTP        math        fuzzy      weights    LLM (grounded)
```

| Phase | File | What it does |
|---|---|---|
| 0. Intake | `hotel_agent/phases/intake.py` | Natural language → validated `SearchQuery`. Gemini structured output, regex fallback |
| 1. Discover | `phases/discover.py` | Queries every provider concurrently; a blocked/slow site becomes a reported error |
| 2. Normalize | `phases/normalize.py` | Tax-inclusive per-night INR, filters, outlier trim, duplicate removal |
| 3. Cluster | `phases/cluster.py` | Same property across sites via fuzzy name match; computes the price spread |
| 4. Rank | `phases/rank.py` | Weighted score + diversity guard → shortlist |
| 5. Narrate | `phases/narrate.py` | Gemini markdown table + trade-offs, grounded on the ranked JSON only |

In mock mode only phases 0 and 5 call the LLM. In live mode, discover also uses
Gemini (web search). Normalise → cluster → rank stay pure Python, which is what
makes them cheap, reproducible and unit-testable.

## Quickstart

```powershell
cd D:\Hotel_rate_langchain
\.venv\Scripts\Activate.ps1          # or: py -3.14 -m venv .venv; .venv\Scripts\pip install -e ".[dev]"
.streamlit run streamlit_app.py      # UI on http://localhost:8501
```

CLI:

```powershell
hotel-agent "3 nights in Goa for 2 adults under 6000"
hotel-agent "homestay in Manali from 12 Dec 2026 to 15 Dec 2026" --mode mock
hotel-agent "2 nights in Jaipur" --json
```

API:

```powershell
uvicorn hotel_agent.api:app --reload
# POST /compare  {"request": "2 nights in Goa for 2"}
# POST /compare  {"query": {"location":"Goa","checkin":"2026-12-20","checkout":"2026-12-23","adults":2}}
# GET  /health
```

Demo cities: **Goa**, **Manali**, **Jaipur** (12 + 6 + 5 properties, each priced by
Goibibo / MakeMyTrip / Agoda / Booking).

## Configuration

Copy `.env.example` to `.env` and fill:

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | placeholder | Enables Gemini for live search, intake and summary. Without it the regex parser and template are used |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Primary model; falls back through `GEMINI_FALLBACK_MODELS` |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.5-flash,gemini-3.5-flash-lite` | Comma-separated fallbacks for 429/503 |
| `HOTEL_AGENT_MODE` | `mock` | `mock` = fixtures, `live` = real web search |
| `LIVE_PROVIDER` | `gemini` | `gemini` = Gemini + Google Search (no browser), `goibibo` = Playwright scraper |
| `LIVE_SEARCH_GROUNDING` | `1` | Set `0` to skip Gemini search and use the live metasearch fallback directly |
| `GOIBIBO_LIVE` | `0` | Enables the optional Goibibo scraper (`LIVE_PROVIDER=goibibo`) |
| `BROWSER_MIN_DELAY_MS` | `9000` | Minimum gap between Goibibo searches |
| `CACHE_TTL_MIN` | `15` | Provider cache TTL |

Ranking weights live in `config.yaml` and sum to 1.

## Live mode (default: Gemini web search)

```powershell
# .env needs a real GEMINI_API_KEY
hotel-agent "2 nights in Goa for 2" --mode live
```

How it behaves:

1. Asks Gemini (with the Google Search tool) for 8–15 currently bookable
   properties with a price and an exact listing URL per booking site.
2. Validates every field: no URL, no price, or a price outside ₹500–₹2,00,000
   means the offer is dropped. The model is instructed to omit anything it did
   not actually see; missing data is never invented.
3. Collects the grounding sources Gemini read and marks offers whose URL was one
   of them (`raw.grounded`).
4. One offer per booking site, so the normalise → cluster → rank pipeline still
   finds cross-site price spreads.
5. Caches results for 15 minutes; a 429/auth/network failure becomes a reported
   provider error, never a crash.

**Free-tier quota:** Google bills for Search grounding, so a free key can return
`429 RESOURCE_EXHAUSTED` for the search tool even though plain chat still works.
The provider then disables grounding for 10 minutes and falls back to **live
pages read server-side** — KAYAK's city/region page (schema.org JSON-LD,
destination resolved from KAYAK's public sitemap) first, then Booking.com's
city page (hotel cards). No browser, no API key, still real current data, and
the fallback is recorded in `raw.via`. Set `LIVE_SEARCH_GROUNDING=0` to use the
fallback directly. Fallback prices are the sites' "from" rates, so treat them as
a strong indication, not a quote for the exact dates.

### Optional: Goibibo scraper

```powershell
\.venv\Scripts\playwright install chromium
$env:LIVE_PROVIDER="goibibo"
$env:GOIBIBO_LIVE="1"
hotel-agent "2 nights in Goa for 2" --mode live
```

It opens Goibibo in a persistent Chromium profile, sniffs the site's own JSON
response, falls back to the DOM selector pack (`providers/packs/goibibo.yaml`),
detects captchas and returns `blocked: …` rather than trying to bypass them.

> **Scraping note:** Goibibo has no public consumer API. Scraping is subject to
> their terms of service; this project is for personal/demo use, keeps requests
> polite, and deliberately does not defeat bot protection. For production,
> plug in an official/partner or licensed API instead — the provider interface
> is designed for that swap.

## Tests (run before deploying)

```powershell
pytest -q                                  # unit + contract + API + UI (mock, offline)
pytest -m "not live and not eval" -q       # exactly what CI runs
pytest -m eval -q                          # DeepEval LLM-judged answer quality (needs real key)
pytest -m live -q                          # real Goibibo scrape (needs GOIBIBO_LIVE=1)
```

`test_gemini_search.py` runs fully offline: a fake Gemini client and fake HTTP
transport cover grounded JSON parsing, fenced JSON, dropped bad offers, quota
classification, the metasearch fallback, and registry selection.

| Suite | Covers |
|---|---|
| `test_pricing.py` | Tax-inclusive per-night math, rounding, INR formatting |
| `test_intake.py` | NL parsing: dates (3 formats), nights, guests, budget, homestay filter |
| `test_normalize.py` | Type/budget/rating filters, sanity range, outlier trim, dedupe |
| `test_cluster.py` | Fuzzy cross-site matching, cheapest pick, price spread, city isolation |
| `test_rank.py` | Top-N, deterministic order, diversity guard, cheapest sort |
| `test_narrate.py` | Grounding check rejects invented prices; empty-result explanation |
| `test_goibibo.py` | Raw payload → offer mapping, selector-pack fallbacks, URL builder |
| `test_gemini_search.py` | Grounded JSON parsing, dropped bad offers, quota fallback, provider selection |
| `test_pipeline.py` | All 6 phases in order, stable output, graph == sequential |
| `test_api.py` | `/health`, structured + NL compare, validation errors |
| `test_ui.py` | Streamlit app boots, lists demo cities, offers the Gemini live-search source |
| `test_secrets_bridge.py` | Streamlit Cloud secrets reach the settings layer without overriding real env vars |
| `evals/test_agent_quality.py` | DeepEval AnswerRelevancy + Faithfulness + ShortlistQuality with a Gemini judge |

The eval suite asserts `price_grounded(...)` first — a deterministic check that
every ₹ amount in the answer exists in the ranked data — then runs the LLM judges.

## Deploy

**Docker (API + UI):**

```powershell
docker compose up --build
# API  http://localhost:8000/docs
# UI   http://localhost:8501
```

**Streamlit Community Cloud (the deployed demo):**

1. Push this repo to GitHub.
2. share.streamlit.io → **New app** → pick the repo, branch `main`, main file `streamlit_app.py`.
3. Click **Advanced settings…** → set Python **3.12**. No build command is needed — Cloud installs `requirements.txt`.
4. Still in **Advanced settings…**, open the **Secrets** box. **There is no file to create or
   upload**: it is a text area in the browser. Paste exactly this (with your key):

```toml
GEMINI_API_KEY = "your-real-key"
GEMINI_MODEL = "gemini-3.5-flash"
GEMINI_FALLBACK_MODELS = "gemini-3.5-flash,gemini-3.5-flash-lite"
HOTEL_AGENT_MODE = "mock"
LIVE_PROVIDER = "gemini"
GOIBIBO_LIVE = "0"
```

5. **Deploy**. To change secrets later: your app → **⋮** menu → **Settings** → **Secrets** → save; the app restarts.

The app copies those values into the environment at startup (Cloud has no `.env`), which is why
the same block works locally, in Cloud, and in Docker env vars.

For local development, put the same block in `.streamlit/secrets.toml`
(start from `.streamlit/secrets.toml.example`). That file is gitignored.

Demo/mock mode needs no browser, so it runs fully on Cloud. Live Gemini search also runs on
Cloud (it is just an HTTPS call from the server), subject to your Gemini quota; the metasearch
fallback needs outbound access to `kayak.co.in` and `duckduckgo.com`. Live Goibibo scraping needs
Chromium, which Cloud does not install; run the Docker image (Render/Fly/Railway) if you need it.

**Render / Fly.io / Railway:** use the Dockerfile; set the same env vars; `/health`
reports mode, the live provider, whether that provider is ready, and whether the LLM is configured.

## Project layout

```
hotel_agent/
  config.py        settings + weights
  models.py        SearchQuery, HotelOffer, Cluster, RankedOffer, ComparisonResult
  pricing.py       tax-inclusive math, INR formatting
  graph.py         LangGraph state machine (same nodes as the fallback)
  pipeline.py      compare() / compare_async()
  api.py           FastAPI
  cli.py           hotel-agent
  ui/app.py        Streamlit
  providers/
    base.py        HotelProvider protocol, ProviderError, BlockedError
    mock.py        deterministic fixture provider (the demo)
    gemini_search.py  live: Gemini + Google Search, metasearch fallback
    goibibo.py     optional Playwright live adapter
    registry.py    mock fan-out vs live provider selection
    packs/goibibo.yaml
  data/fixtures/   goa.json, manali.json, jaipur.json
tests/             unit, contract, pipeline, API, UI, evals, live
scripts/record_fixture.py
```

## Known limits

- Live prices are best-effort: models, search results and OTAs change often and rate-limit. Failures are reported, never hidden.
- Gemini's Search grounding is a billed feature; free-tier keys often get `429` for it while normal
  chat still works. The provider degrades to live KAYAK/Booking city pages and records the path in
  `raw.via`. Those pages show "from" prices, which may not match the exact stay dates.
- Some networks (corporate firewalls, some ISPs) cannot reach the OTA hosts at all. The Goibibo
  provider then returns `network: …`, the live test skips, and the demo path keeps working. Run
  `python scripts/probe_goibibo.py` to check reachability before blaming the parser.
- Ranking is explainable but heuristic; adjust `config.yaml` to taste.
- Only INR is wired. That is an intentional seam: add an FX table for other currencies.
- Prices are cached for 15 minutes; the narrative always says to confirm on the booking page.
