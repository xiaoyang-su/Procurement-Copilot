import pymupdf
import pytest

from pdf_parser import PDFExtractionError, extract_pdf_text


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
