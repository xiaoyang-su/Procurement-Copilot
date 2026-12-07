from decimal import Decimal

import pytest

from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.decision import evaluate_decision
from procurement_copilot.models import ExtractedField
from procurement_copilot.pdf_parser import PageText
from procurement_copilot.requirements import ProcurementRequirements


MONITOR = "24-inch Full HD office monitor"


@pytest.fixture
def offer(make_quote):
    def build(name, *, quantity="20", unit_price="50", items=None, **overrides):
        quote = make_quote(name, items=items if items is not None else [(MONITOR, quantity, unit_price)],
                           **({"quoted_total": None} | overrides))
        lines = []
        for item in quote.line_items:
            lines.extend((label, getattr(item, key).value) for label, key in (
                ("Product", "description"), ("Quantity", "quantity"), ("Unit price", "unit_price"),
            ))
        lines.extend((label, getattr(quote, key).value) for label, key in (
            ("Currency", "currency"), ("Shipping", "shipping"), ("Tax", "tax"),
            ("Other charges", "other_charges"), ("Total price", "quoted_total"),
            ("Delivery", "delivery"), ("Warranty", "warranty"),
        ))
        page = PageText(1, "\n".join(f"{label}: {value}" for label, value in lines if value is not None))
        return f"{name}.pdf", [page], ReviewedQuote(quote)
    return build


def requirements(**overrides):
    return ProcurementRequirements.model_validate({
        "products": [{"description": MONITOR, "quantity": "20"}],
        "currency": "USD",
    } | overrides)


def check(offer, label):
    return next(check for check in offer.checks if check.label == label)


@pytest.mark.parametrize(("unit_price", "selected"), [("40", 1), ("50", 0)])
def test_decision_compares_order_totals_at_or_above_the_minimum(offer, unit_price, selected):
    result = evaluate_decision(requirements(), [offer("A"), offer("B", quantity="24", unit_price=unit_price)])
    assert result.status == "recommended"
    assert result.selected == (selected,)
    assert result.offers[0].total == Decimal("1000")
    assert result.offers[1].total == Decimal(unit_price) * 24
    coverage = result.offers[1].checks[0]
    assert coverage.status == "PASS"
    assert coverage.reason == "24 offered. 4 above the requested minimum."
    assert coverage.sources[1].excerpt.endswith("Quantity: 24")


@pytest.mark.parametrize("other_eligible", [True, False])
def test_decision_flags_unrequested_products_for_buyer_review(offer, other_eligible):
    normal = offer("A", quantity="20" if other_eligible else "19")
    bundle = offer("B", items=[(MONITOR, "20", "30"), ("Stand", "2", "10")])
    result = evaluate_decision(requirements(), [normal, bundle])
    assert result.status == ("recommended" if other_eligible else "needs_review")
    assert result.selected == ((0,) if other_eligible else ())
    bundled_offer = result.offers[1]
    assert bundled_offer.eligibility == "PASS"
    assert bundled_offer.price.status == "FAIL"
    assert "Stand (quantity 2)" in bundled_offer.price.reason
    assert bundled_offer.price.sources[0].excerpt == "Product: Stand"


def test_decision_can_reject_the_cheapest_order(offer):
    req = requirements(max_delivery={"days": 7, "unit": "business_days"}, minimum_warranty_months=24)
    result = evaluate_decision(req, [
        offer("A", unit_price="40", delivery="10 business days", warranty="3 years"),
        offer("B", delivery="7 business days", warranty="2 years"),
    ])
    assert result.status == "recommended"
    assert result.selected == (1,)
    assert result.offers[0].total == Decimal("800")
    assert result.offers[0].eligibility == "FAIL"
    assert check(result.offers[0], "Delivery").status == "FAIL"
    assert check(result.offers[1], "Warranty").reason == "24 months offered. Minimum 24 months."


@pytest.mark.parametrize(("unit_price", "expected"), [
    ("40", "needs_review"), ("50", "needs_review"), ("60", "recommended"),
])
def test_decision_checks_whether_an_unresolved_offer_can_change_the_outcome(offer, unit_price, expected):
    req = requirements(max_delivery={"days": 7, "unit": "business_days"})
    result = evaluate_decision(req, [offer("A"), offer("B", unit_price=unit_price, delivery=None)])
    assert result.status == expected
    assert result.offers[1].price.status == "PASS"
    assert check(result.offers[1], "Delivery").status == "UNKNOWN"
    assert result.blocking == ((1,) if expected == "needs_review" else ())


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"shipping": None}, "shipping (missing)"),
    ({"quoted_total": "550"}, "quoted_total (mismatch)"),
    ({"unit_price": "POA"}, "line_items[1].unit_price (invalid)"),
])
def test_decision_abstains_when_a_competing_total_is_unreliable(offer, overrides, reason):
    result = evaluate_decision(requirements(max_budget="1000"), [offer("A"), offer("B", **overrides)])
    assert result.status == "needs_review"
    assert result.blocking == (1,)
    uncertain = result.offers[1]
    assert uncertain.total is None
    assert uncertain.price.status == "UNKNOWN"
    assert check(uncertain, "Budget").status == "UNKNOWN"
    assert reason in uncertain.price.reason


def test_decision_distinguishes_ties_and_ineligible_offers(offer):
    result = evaluate_decision(requirements(), [offer("A"), offer("B", quantity="25", unit_price="40")])
    assert result.status == "tie"
    assert result.selected == (0, 1)
    result = evaluate_decision(requirements(), [offer("A", quantity="19"), offer("B", currency="EUR")])
    assert result.status == "no_eligible_offer"
    assert result.selected == ()
    assert result.offers[0].checks[0].status == "FAIL"
    assert check(result.offers[1], "Currency").status == "FAIL"


@pytest.mark.parametrize("delivery", ["5 calendar days", "5 days", "5–7 business days", "5 business days after approval"])
def test_decision_does_not_infer_delivery_units_or_conditions(offer, delivery):
    req = requirements(max_delivery={"days": 7, "unit": "business_days"})
    result = evaluate_decision(req, [offer("A", delivery=delivery), offer("B")])
    assert result.status == "needs_review"
    assert check(result.offers[0], "Delivery").status == "UNKNOWN"


def test_decision_treats_only_supported_values_as_comparable(offer):
    result = evaluate_decision(requirements(minimum_warranty_months=12), [
        offer("A", currency="US$", warranty="1 year on parts"),
        offer("B"),
    ])
    assert result.status == "needs_review"
    assert check(result.offers[0], "Currency").status == "UNKNOWN"
    assert check(result.offers[0], "Warranty").status == "UNKNOWN"
    assert result.offers[0].price.status == "UNKNOWN"


def test_decision_preserves_zero_limits_and_inclusive_boundaries(offer):
    req = requirements(max_budget="0", max_delivery={"days": 0, "unit": "calendar_days"}, minimum_warranty_months=0)
    result = evaluate_decision(req, [
        offer("A", unit_price="0", delivery="0 calendar days", warranty="0 months"),
        offer("B", unit_price="0.01", delivery="1 calendar day", warranty=None),
    ])
    assert result.status == "recommended"
    assert result.offers[0].total == Decimal("0")
    assert all(check.status == "PASS" for check in result.offers[0].checks)
    assert [check(result.offers[1], label).status for label in ("Budget", "Delivery", "Warranty")] == [
        "FAIL", "FAIL", "UNKNOWN",
    ]


@pytest.mark.parametrize("items", [
    [],
    [(MONITOR, None, "50")],
    [(MONITOR, "15", "50"), (None, "5", "50")],
    [(MONITOR, "10", "50"), (MONITOR, "10", "50")],
])
def test_decision_requires_unambiguous_product_coverage(offer, items):
    result = evaluate_decision(requirements(), [offer("A", items=items), offer("B")])
    assert result.status == "needs_review"
    assert result.offers[0].checks[0].status == "UNKNOWN"


def test_decision_reports_unverified_scope_even_with_enough_verified_units(offer):
    first = offer("A", items=[(MONITOR, "20", "30"), ("Stand", "2", "10")])
    first[2].quote.line_items[1].description.page = None
    result = evaluate_decision(requirements(), [first, offer("B")])
    assert result.status == "needs_review"
    assert result.blocking == (0,)
    uncertain = result.offers[0]
    assert uncertain.eligibility == "PASS"
    assert uncertain.price.status == "UNKNOWN"
    assert uncertain.price.sources[0].path == "line_items[2].description"


def test_decision_awaits_evidence_and_recalculates_from_a_saved_correction(offer):
    first = offer("A", unit_price="40")
    review = first[2]
    review.quote.delivery = ExtractedField(value="7 business days", page=1)
    req = requirements(max_delivery={"days": 7, "unit": "business_days"})
    result = evaluate_decision(req, [first, offer("B")])
    assert result.status == "needs_review"
    delivery = check(result.offers[0], "Delivery")
    assert delivery.status == "UNKNOWN"
    assert delivery.sources[0].page == 1
    assert delivery.sources[0].excerpt is None

    review.quote.delivery.page = None
    review.corrected.add((None, "delivery"))
    result = evaluate_decision(req, [first, offer("B")])
    assert result.status == "recommended"
    assert result.selected == (0,)
    delivery = check(result.offers[0], "Delivery")
    assert delivery.status == "PASS"
    assert delivery.sources[0].corrected
    assert delivery.sources[0].page is None
    assert delivery.sources[0].excerpt is None
