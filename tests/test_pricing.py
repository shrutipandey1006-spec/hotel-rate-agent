from decimal import Decimal

from hotel_agent.pricing import inr, per_night_total, savings


def test_tax_inclusive_per_night():
    per_night, total = per_night_total(Decimal("3000"), Decimal("1620"), 3)
    assert total == Decimal("10620")
    assert per_night == Decimal("3540")


def test_rounding_to_whole_rupee():
    per_night, total = per_night_total(Decimal("1000"), Decimal("100"), 3)
    assert total == Decimal("3100")
    assert per_night == Decimal("1033")


def test_savings_never_negative():
    assert savings(Decimal("2000"), Decimal("2400")) == Decimal("400")
    assert savings(Decimal("2400"), Decimal("2000")) == Decimal("0")


def test_indian_digit_grouping():
    assert inr(Decimal("1008")) == "1,008"
    assert inr(Decimal("999")) == "999"
    assert inr(Decimal("1234567")) == "12,34,567"


def test_nights_must_be_positive():
    try:
        per_night_total(Decimal("100"), Decimal("0"), 0)
    except ValueError as exc:
        assert "nights" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")
