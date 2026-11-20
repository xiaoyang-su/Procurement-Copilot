from decimal import Decimal
from comparison import calculated_total, comparison_eligible, term_leaders
from test_app import quote


def test_calculation_missing_components_and_comparability():
    quotes = [quote("A", "165", "300", "3600", "5 days", "12 months"),
              quote("B", "172", "40", "3480", "10 days", "36 months"),
              quote("C", "179", "0", "3580", "7 days", "24 months")]
    assert [calculated_total(q) for q in quotes] == [Decimal("3600"), Decimal("3480"), Decimal("3580")]
    assert comparison_eligible(quotes, True)
    assert term_leaders(quotes, "delivery", False) == ["A"]
    assert term_leaders(quotes, "warranty", True) == ["B"]
    quotes[0].delivery.value = "5–10 days"
    assert term_leaders(quotes, "delivery", False) == []
    assert not comparison_eligible(quotes, False)
    quotes[0].shipping.value = None
    assert calculated_total(quotes[0]) is None
    quotes[1].currency.value = "EUR"
    assert not comparison_eligible(quotes, True)


def test_malformed_numbers_are_not_calculated():
    q = quote("A", "165", "unknown", "3600", "5 days", "12 months")
    assert calculated_total(q) is None
