from decimal import Decimal
from types import SimpleNamespace

import pymupdf
import pytest

from procurement_copilot.comparison import calculated_total
from procurement_copilot.llm import extract_quote
from procurement_copilot.pdf_parser import PDFExtractionError, extract_pdf_text


def make_pdf(*pages: str) -> bytes:
    with pymupdf.open() as document:
        for text in pages:
            page = document.new_page()
            if text:
                page.insert_text((72, 72), text)
        return document.tobytes()


def test_extracts_realistic_quotation_with_page_references():
    content = make_pdf(
        "Acme Office Supplies\nQuote: 10 chairs at USD 125 each\nTotal: USD 1,250",
        "Delivery: 14 days\nWarranty: 12 months\nValid until: 2027-01-31",
    )
    pages = extract_pdf_text(content)
    assert [page.page_number for page in pages] == [1, 2]
    assert "Total: USD 1,250" in pages[0].text
    assert "Warranty: 12 months" in pages[1].text


def test_legacy_single_product_pdf_extracts_one_line_item(make_quote):
    content = make_pdf(
        "Supplier: Northstar Office Supply\nProduct: 24-inch Full HD office monitor\n"
        "Quantity: 20\nCurrency: USD\nUnit price: 165.00\nShipping cost: 300.00\n"
        "Tax: 0.00\nOther charges: 0.00\nTotal price: 3600.00"
    )
    quote = make_quote(
        "Northstar Office Supply", [("24-inch Full HD office monitor", "20", "165.00")],
        shipping="300.00", quoted_total="3600.00",
    )

    def generate_content(*, contents, **kwargs):
        assert "Product: 24-inch Full HD office monitor\nQuantity: 20" in contents
        assert "Unit price: 165.00" in contents
        return SimpleNamespace(text=quote.model_dump_json())

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result = extract_quote(client, extract_pdf_text(content))
    assert len(result.line_items) == 1
    assert result.line_items[0].description.page == 1
    assert calculated_total(result) == Decimal("3600.00")


@pytest.mark.parametrize("content", [b"", b"not a PDF"])
def test_rejects_missing_or_malformed_input(content):
    with pytest.raises(PDFExtractionError):
        extract_pdf_text(content)


def test_rejects_pdf_without_text():
    with pytest.raises(PDFExtractionError, match="No extractable text"):
        extract_pdf_text(make_pdf(""))


def test_retains_empty_page_alongside_text():
    pages = extract_pdf_text(make_pdf("Quote", ""))
    assert pages[1].page_number == 2
    assert pages[1].text == ""
