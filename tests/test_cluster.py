from hotel_agent.config import Settings
from hotel_agent.phases.cluster import normalize_name, run_cluster, same_property

from tests.conftest import offer


def test_name_normalisation_strips_generic_words():
    assert normalize_name("The Taj Fort Aguada Resort & Spa") == "taj fort aguada"


def test_same_property_across_sites():
    assert same_property("Taj Fort Aguada Resort & Spa", "Taj Fort Aguada", 88)
    assert not same_property("Sun Village Resort", "Blue Bay Beach Resort", 88)


def test_cluster_picks_cheapest_and_computes_spread(settings: Settings):
    offers = [
        offer("Taj Fort Aguada Resort & Spa", "goibibo", 9200),
        offer("Taj Fort Aguada", "booking", 9700),
        offer("Taj Fort Aguada Resort", "agoda", 9000),
        offer("Blue Bay Beach Resort", "goibibo", 3300),
    ]
    clusters = run_cluster(offers, settings)
    assert len(clusters) == 2
    taj = next(c for c in clusters if "Taj" in c.name)
    assert taj.best.provider == "agoda"
    assert taj.price_spread == 700
    assert taj.sites == ["agoda", "booking", "goibibo"]


def test_different_cities_never_merge(settings: Settings):
    offers = [offer("Hotel Sunshine", "goibibo", 3000, city="Goa"),
              offer("Hotel Sunshine", "agoda", 3000, city="Manali")]
    assert len(run_cluster(offers, settings)) == 2
