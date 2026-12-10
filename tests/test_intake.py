from datetime import date

from hotel_agent.phases.intake import extract_dates, extract_location, parse_request

TODAY = date(2026, 12, 10)


def test_full_request():
    query, notes = parse_request("3 nights in Goa for 2 adults under 6000", today=TODAY)
    assert query.location == "Goa"
    assert query.nights == 3
    assert query.adults == 2
    assert query.max_price_per_night == 6000
    assert query.checkin == date(2026, 12, 24)
    assert notes  # default dates are reported, never hidden


def test_explicit_text_dates():
    query, _ = parse_request("from 12 Dec 2026 to 15 Dec 2026 in Manali for 2", today=TODAY)
    assert query.location == "Manali"
    assert (query.checkin, query.checkout) == (date(2026, 12, 12), date(2026, 12, 15))
    assert query.nights == 3


def test_iso_dates():
    query, _ = parse_request("2026-12-12 to 2026-12-15 jaipur", today=TODAY)
    assert query.location == "Jaipur"
    assert query.nights == 3


def test_single_date_plus_nights():
    query, _ = parse_request("4 nights from 20 Dec 2026 in goa", today=TODAY)
    assert query.checkin == date(2026, 12, 20)
    assert query.checkout == date(2026, 12, 24)


def test_homestay_filter():
    query, _ = parse_request("homestay in Manali for 2", today=TODAY)
    assert query.property_types == ["homestay"]


def test_cheapest_sort():
    query, _ = parse_request("cheap stay in Goa", today=TODAY)
    assert query.sort == "cheapest"


def test_missing_location_falls_back_with_note():
    query, notes = parse_request("3 nights for 2 adults", today=TODAY)
    assert query.location == "Goa"
    assert any("defaulted to Goa" in note for note in notes)


def test_extract_location_and_dates_helpers():
    assert extract_location("somewhere in Udaipur please") == "Udaipur"
    dates = extract_dates("12/12/2026 to 15/12/2026", TODAY)
    assert dates == [date(2026, 12, 12), date(2026, 12, 15)]


def test_structured_query_validation():
    from hotel_agent.models import SearchQuery

    try:
        SearchQuery(location="Goa", checkin=date(2026, 12, 20), checkout=date(2026, 12, 19))
    except ValueError as exc:
        assert "checkout" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected validation error")
