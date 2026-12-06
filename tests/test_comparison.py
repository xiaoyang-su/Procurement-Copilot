from decimal import Decimal

import pytest

from procurement_copilot.comparison import (
    RankingBlocker, calculated_total, comparison_eligible, comparison_scope_matches,
    line_subtotal, ranking, ranking_with_blockers, term_leaders,
)
from procurement_copilot.comparison_lookup import ComparisonLookup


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
    assert comparison_eligible(quotes)
    assert ranking([quotes[0], quotes[2]]) == [[0], [1]]
    quotes[0].line_items[0].description.value = "  MONITOR  "
    quotes[0].quoted_total.value = None
    assert comparison_eligible(quotes)


@pytest.mark.parametrize("count", [0, 1, 4])
def test_rejects_unsupported_quote_counts(quotes, count):
    selected = (quotes * 2)[:count]
    assert ranking_with_blockers(selected) == (None, [RankingBlocker("quote_count")])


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
    assert not comparison_eligible(quotes)


def test_same_total_quantity_with_different_line_quantities_disables_ranking(quotes):
    quotes[0].line_items[0].quantity.value = "19"
    quotes[0].line_items[1].quantity.value = "21"
    quotes[0].quoted_total.value = "3833"
    assert calculated_total(quotes[0]) == Decimal("3833")
    assert not comparison_eligible(quotes)


@pytest.mark.parametrize(("field", "value"), [
    ("description", None), ("quantity", None), ("quantity", "unknown"),
    ("unit_price", None), ("unit_price", "17,2"),
])
def test_incomplete_or_malformed_line_disables_calculation_and_ranking(quotes, field, value):
    getattr(quotes[0].line_items[1], field).value = value
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes)


def test_no_line_items_disables_calculation_and_ranking(quotes):
    quotes[0].line_items.clear()
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes)


@pytest.mark.parametrize(("field", "value"), [
    ("shipping", None), ("tax", None), ("other_charges", None), ("shipping", "unknown"),
])
def test_unavailable_quote_charges_disable_calculation_and_ranking(quotes, field, value):
    getattr(quotes[0], field).value = value
    assert calculated_total(quotes[0]) is None
    assert not comparison_eligible(quotes)


@pytest.mark.parametrize(("field", "value"), [
    ("currency", "EUR"), ("currency", None), ("quoted_total", "3981"), ("quoted_total", "3,98,0"),
])
def test_currency_and_quoted_total_rules(quotes, field, value):
    getattr(quotes[0], field).value = value
    assert calculated_total(quotes[0]) == Decimal("3980")
    assert not comparison_eligible(quotes)


def test_shared_missing_currency_still_disables_ranking(quotes):
    for quote in quotes:
        quote.currency.value = "Not specified"
    assert not comparison_eligible(quotes)


def test_reports_all_ranking_blockers_with_quote_and_field(quotes):
    quotes[0].currency.value = "EUR"
    quotes[0].shipping.value = "unknown"
    quotes[1].line_items[0].quantity.value = "19"
    quotes[2].line_items[0].description.value = "Screen arm"
    quotes[2].quoted_total.value = "3999"

    order, blockers = ranking_with_blockers(quotes)
    assert order is ranking(quotes) is None
    assert not comparison_scope_matches(quotes)
    assert {(b.reason, b.quote_index, b.field) for b in blockers} == {
        ("currency_mismatch", 0, "currency"),
        ("currency_mismatch", 1, "currency"),
        ("currency_mismatch", 2, "currency"),
        ("quantity_mismatch", 0, "line_items[1].quantity"),
        ("quantity_mismatch", 1, "line_items[1].quantity"),
        ("quantity_mismatch", 2, "line_items[2].quantity"),
        ("product_mismatch", 0, "line_items[2].description"),
        ("product_mismatch", 1, "line_items[2].description"),
        ("product_mismatch", 2, "line_items[1].description"),
        ("invalid", 0, "shipping"),
        ("mismatch", 1, "quoted_total"),
        ("mismatch", 2, "quoted_total"),
    }


def test_known_product_mismatch_is_reported_alongside_an_unidentified_line(quotes):
    quotes[0].line_items[0].description.value = "Screen arm"
    quotes[0].line_items[1].description.value = None
    order, blockers = ranking_with_blockers(quotes)
    assert order is None
    assert blockers == [
        RankingBlocker("missing", 0, "line_items[2].description"),
        RankingBlocker(
            "product_mismatch", 0, "line_items[1].description", "Screen arm",
            product="Screen arm", missing_quote_indices=(1, 2),
        ),
    ]

    quotes[2].line_items[1].description.value = None
    _, blockers = ranking_with_blockers(quotes)
    screen_arm = next(blocker for blocker in blockers if blocker.product == "Screen arm")
    assert screen_arm.missing_quote_indices == (1,)


def test_explicit_zero_shipping_and_ties_are_eligible(quotes):
    quotes[0].shipping.value = "0"
    quotes[0].quoted_total.value = None
    quotes[2].shipping.value = "240"
    quotes[2].quoted_total.value = "3940"
    lookup = ComparisonLookup([(f"{index}.pdf", quote) for index, quote in enumerate(quotes)])
    first, _, third = [quote["quote_id"] for quote in lookup.catalog]
    args = {"quote_id": first, "compare_to_quote_id": third}
    facts = lookup.get_comparison_result(args)
    assert ranking(quotes) == [[0, 2], [1]]
    assert facts["ranked_groups"] == [[lookup.catalog[0], lookup.catalog[2]], [lookup.catalog[1]]]
    assert Decimal(facts["difference"]["total_difference"]) == 0
    assert facts["breakdowns"][0]["charges"]["shipping"]["amount"] == "0"
    assert facts["breakdowns"][0]["quoted_total_status"] == "missing"

    quotes[0].shipping.value = None
    facts = lookup.get_comparison_result(args)
    assert ranking(quotes) is None
    assert facts["ranked_groups"] is facts["difference"] is None
    assert facts["blockers"] == [
        {"reason": "missing", "field": "shipping", "detail": None, "quote": lookup.catalog[0]},
    ]
    assert facts["breakdowns"][0]["charges"]["shipping"]["amount"] is None
    assert facts["breakdowns"][0]["calculated_total"] is None


@pytest.mark.parametrize("value, reason", [(None, "missing"), ("several", "invalid"), ("0", "nonpositive_quantity")])
def test_quantity_blocker_points_to_exact_line(quotes, value, reason):
    quotes[0].line_items[1].quantity.value = value
    order, blockers = ranking_with_blockers(quotes)
    assert order is None
    assert blockers.count(RankingBlocker(reason, 0, "line_items[2].quantity")) == 1


@pytest.mark.parametrize("args", [
    None, [], {"quote_id": None}, {"quote_id": 0}, {"shipping": 0}, {"compare_to_quote_id": "unknown"},
])
def test_comparison_lookup_rejects_malformed_arguments(quotes, args):
    lookup = ComparisonLookup([("example.pdf", quote) for quote in quotes])
    assert lookup.get_comparison_result(args) == {"status": "invalid_arguments"}
