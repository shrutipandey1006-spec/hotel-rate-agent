from datetime import date

from hotel_agent.models import SearchQuery
from hotel_agent.phases.normalize import run_normalize

from tests.conftest import offer


def query(**kwargs) -> SearchQuery:
    base = dict(location="Goa", checkin=date(2026, 12, 20), checkout=date(2026, 12, 23))
    base.update(kwargs)
    return SearchQuery(**base)


def test_filters_by_property_type():
    offers = [offer("Hotel A", "goibibo", 3000, property_type="hotel"),
              offer("Homestay B", "goibibo", 3000, property_type="homestay")]
    kept, _ = run_normalize(offers, query(property_types=["homestay"]))
    assert [o.name for o in kept] == ["Homestay B"]


def test_filters_by_budget_and_rating():
    offers = [
        offer("Cheap", "goibibo", 2500, rating=4.5),
        offer("Pricey", "goibibo", 9000, rating=4.5),
        offer("Low rated", "goibibo", 2500, rating=3.0),
    ]
    kept, _ = run_normalize(offers, query(max_price_per_night=6000, min_rating=4.0))
    assert [o.name for o in kept] == ["Cheap"]


def test_sanity_range_drops_impossible_prices():
    offers = [offer("Free", "goibibo", 100), offer("Absurd", "goibibo", 500_000),
              offer("Normal", "goibibo", 3000)]
    kept, _ = run_normalize(offers, query())
    assert [o.name for o in kept] == ["Normal"]


def test_outlier_trim_reports_note():
    offers = [offer(f"Hotel {i}", "goibibo", 3000 + i * 10) for i in range(5)]
    offers.append(offer("Outlier", "agoda", 99_000))
    kept, notes = run_normalize(offers, query())
    assert all(o.name != "Outlier" for o in kept)
    assert any("outlier" in note.lower() for note in notes)


def test_exact_duplicates_removed():
    same = offer("Hotel A", "goibibo", 3000)
    kept, _ = run_normalize([same, same.model_copy()], query())
    assert len(kept) == 1


def test_area_filter_when_hinted():
    offers = [offer("Beach", "goibibo", 3000, area="Candolim"),
              offer("Hill", "goibibo", 3000, area="Anjuna")]
    kept, _ = run_normalize(offers, query(area="Candolim"))
    assert [o.name for o in kept] == ["Beach"]
