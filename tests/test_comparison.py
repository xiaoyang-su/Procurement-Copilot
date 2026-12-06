from decimal import Decimal

import pytest

from procurement_copilot.comparison import calculated_total, comparison_eligible, line_subtotal, term_leaders


@pytest.fixture
def quotes(make_quote):
    return [
        make_quote("BluePeak", [("Monitor", "20", "172"), ("Stand", "20", "25")],
                   shipping="40", quoted_total="3,980", delivery="10 days", warranty="36 months"),
        make_quote("Cedar", [("monitor", "20.0", "179"), (" Stand ", "20", "24")],
                   quoted_total="4060", delivery="7 days", warranty="24 months"),
        make_quote("Northstar", [("Stand", "20", "20"), ("Monitor", "20", "165")],
                   shipping="300", quoted_total="4000"),
    ]


def test_uses_decimal_for_each_line_and_adds_quote_charges_once(make_quote):
    quote = make_quote(
        items=[("Monitor", "2", "10.15"), ("Stand", "0.5", "2.01")],
        shipping="1.20", tax="0.51", other_charges="0.50",
    )
    assert [line_subtotal(item) for item in quote.line_items] == [Decimal("20.30"), Decimal("1.005")]
    assert calculated_total(quote) == Decimal("23.515")


def test_matches_products_and_quantities_independently_of_order(quotes):
    assert [calculated_total(q) for q in quotes] == [Decimal("3980"), Decimal("4060"), Decimal("4000")]
    assert comparison_eligible(quotes, True)
    assert not comparison_eligible(quotes, False)
    quotes[0].line_items[0].description.value = "  MONITOR  "
    quotes[0].quoted_total.value = None
    assert comparison_eligible(quotes, True)


def test_reports_term_leaders_only_for_comparable_units(quotes):
    quotes[2].delivery.value = "5 days"
    assert term_leaders(quotes, "delivery", highest=False) == ["Northstar"]
    assert term_leaders(quotes, "warranty", highest=True) == ["BluePeak"]
    quotes[2].delivery.value = "5–10 days"
    assert term_leaders(quotes, "delivery", highest=False) == []


@pytest.mark.parametrize("first,second", [("Monitor", "Different stand"), ("Stand", " stand ")])
def test_different_or_ambiguous_products_disable_ranking(quotes, first, second):
    quotes[0].line_items[0].description.value = first
    quotes[0].line_items[1].description.value = second
    assert calculated_total(quotes[0]) == Decimal("3980")
    assert not comparison_eligible(quotes, True)


def test_same_total_quantity_with_different_line_quantities_disables_ranking(quotes):
    quotes[0].line_items[0].quantity.value = "19"
    quotes[0].line_items[1].quantity.value = "21"
    quotes[0].quoted_total.value = "3833"
    assert calculated_total(quotes[0]) == Decimal("3833")
    assert not comparison_eligible(quotes, True)


@pytest.mark.parametrize(("field", "value"), [
    ("description", None), ("quantity", None), ("quantity", "unknown"),
    ("unit_price", None), ("unit_price", "17,2"),
])
def test_incomplete_or_malformed_line_disables_calculation_and_ranking(quotes, field, value):
    getattr(quotes[0].line_items[1], field).value = value
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes, True)


def test_no_line_items_disables_calculation_and_ranking(quotes):
    quotes[0].line_items.clear()
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes, True)


@pytest.mark.parametrize(("field", "value"), [
    ("shipping", None), ("tax", None), ("other_charges", None), ("shipping", "unknown"),
])
def test_unavailable_quote_charges_disable_calculation_and_ranking(quotes, field, value):
    getattr(quotes[0], field).value = value
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes, True)


@pytest.mark.parametrize(("field", "value"), [
    ("currency", "EUR"), ("currency", None), ("quoted_total", "3981"), ("quoted_total", "3,98,0"),
])
def test_currency_and_quoted_total_rules(quotes, field, value):
    getattr(quotes[0], field).value = value
    assert calculated_total(quotes[0]) == Decimal("3980")
    assert not comparison_eligible(quotes, True)


def test_shared_missing_currency_still_disables_ranking(quotes):
    for quote in quotes:
        quote.currency.value = "Not specified"
    assert not comparison_eligible(quotes, True)
