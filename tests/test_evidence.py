from pathlib import Path

import pytest

from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.models import ExtractedField
from procurement_copilot.pdf_parser import PageText, extract_pdf_text


SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"


@pytest.mark.parametrize(("name", "field", "value", "line", "excerpt"), [
    ("bluepeak.pdf", "shipping", "40", None, "Shipping cost: 40.00"),
    ("northstar.pdf", "shipping", "300", None, "Shipping cost: 300.00"),
    ("cedar.pdf", "unit_price", "24.0", 1,
     "Product: Adjustable desktop monitor stand\nQuantity: 20\nUnit price: 24.00"),
])
def test_verifies_demo_pdf_fields(make_quote, name, field, value, line, excerpt):
    pages = extract_pdf_text((SAMPLES / name).read_bytes())
    quote = make_quote(items=[
        ("24-inch Full HD office monitor", "20", "179"),
        ("Adjustable desktop monitor stand", "20", value),
    ], shipping=value)
    lookup = QuoteEvidence([(name, pages, ReviewedQuote(quote))])
    catalog = lookup.catalog[0]
    args = {"quote_id": catalog["quote_id"], "field": field}
    if line is not None:
        args["line_id"] = catalog["lines"][line]["line_id"]
    result = lookup.get_quote_evidence(args)
    assert result["status"] == "verified"
    assert result["origin"] == "ai_extraction"
    assert (result["value"], result["currency"], result["file_name"], result["page"]) == (value, "USD", name, 1)
    assert result["excerpt"] == excerpt
    assert excerpt in pages[0].text


def test_validates_field_and_session_scoped_ids(make_quote):
    record = ("acme.pdf", [PageText(1, "Shipping: 0.00")], ReviewedQuote(make_quote()))
    lookup = QuoteEvidence([record, record])
    first, second = lookup.catalog
    args = {"quote_id": first["quote_id"], "field": "shipping"}
    for invalid in (
        None, [],
        args | {"quote_id": "does-not-exist"},
        args | {"field": "calculated_total"},
        args | {"field": []},
        args | {"path": "acme.pdf"},
        args | {"url": "https://example.com/acme.pdf"},
        args | {"line_id": first["lines"][0]["line_id"]},
        args | {"field": "unit_price"},
        args | {"field": "unit_price", "line_id": second["lines"][0]["line_id"]},
        args | {"field": "unit_price", "line_id": []},
    ):
        assert lookup.get_quote_evidence(invalid) == {"status": "invalid_arguments"}
    assert lookup.get_quote_evidence(args)["status"] == "verified"
    assert QuoteEvidence([record]).get_quote_evidence(args) == {"status": "invalid_arguments"}


@pytest.mark.parametrize(("value", "page", "corrected", "status", "expected_page", "excerpt"), [
    (None, None, False, "missing_value", None, None),
    ("40", 2, False, "evidence_not_found", 2, None),
    ("40", 9, False, "evidence_not_found", None, None),
    ("45", 1, False, "evidence_not_found", 1, None),
    ("45", None, True, "evidence_not_found", None, None),
    ("45", 1, True, "evidence_not_found", 1, None),
    ("40", 1, True, "verified", 1, "Shipping: USD 40.00"),
])
def test_distinguishes_current_value_and_verified_page(
    make_quote, value, page, corrected, status, expected_page, excerpt,
):
    quote = make_quote()
    quote.shipping = ExtractedField(value=value, page=page)
    pages = [PageText(1, "Shipping: USD 40.00\nTax: 45.00"), PageText(2, "Quantity: 40")]
    review = ReviewedQuote(quote, {(None, "shipping")} if corrected else set())
    lookup = QuoteEvidence([("acme.pdf", pages, review)])
    result = lookup.get_quote_evidence({"quote_id": lookup.catalog[0]["quote_id"], "field": "shipping"})
    assert (result["status"], result["value"], result["page"], result["excerpt"]) == (
        status, value, expected_page, excerpt,
    )
    assert result["origin"] == ("corrected" if corrected else "ai_extraction")


@pytest.mark.parametrize(("source", "status"), [
    ("Freight: $1,240.00", "verified"),
    ("Freight: EUR 1,240.00", "evidence_not_found"),
    ("Freight: 124,000", "evidence_not_found"),
    ("Freight: 1,240.00–2,000.00", "evidence_not_found"),
    ("Freight: 1,240.00\nShipping: 2,000.00", "evidence_not_found"),
])
def test_matches_whole_labeled_amount_with_existing_number_rules(make_quote, source, status):
    lookup = QuoteEvidence([("acme.pdf", [PageText(1, source)], ReviewedQuote(make_quote(shipping="1240")))])
    result = lookup.get_quote_evidence({"quote_id": lookup.catalog[0]["quote_id"], "field": "shipping"})
    assert result["status"] == status
    assert result["excerpt"] == (source if status == "verified" else None)


def test_line_field_does_not_borrow_another_product_price(make_quote):
    pages = extract_pdf_text((SAMPLES / "cedar.pdf").read_bytes())
    quote = make_quote(items=[("Adjustable desktop monitor stand", "20", "179")])
    lookup = QuoteEvidence([("cedar.pdf", pages, ReviewedQuote(quote))])
    catalog = lookup.catalog[0]
    result = lookup.get_quote_evidence({
        "quote_id": catalog["quote_id"], "field": "unit_price", "line_id": catalog["lines"][0]["line_id"],
    })
    assert result["page"] == 1
    assert result["excerpt"] is None
    assert result["status"] == "evidence_not_found"
