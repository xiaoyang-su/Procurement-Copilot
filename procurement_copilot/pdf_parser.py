"""Extract page text from text-based supplier quotation PDFs."""

from dataclasses import dataclass

import pymupdf


class PDFExtractionError(ValueError):
    """The uploaded document cannot be read as a text-based PDF."""


@dataclass(frozen=True)
class PageText:
    page_number: int
    text: str


def extract_pdf_text(content: bytes) -> list[PageText]:
    if not content:
        raise PDFExtractionError("The uploaded file is empty.")
    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if document.needs_pass:
                raise PDFExtractionError("Password-protected PDFs are not supported.")
            pages = [PageText(index + 1, page.get_text().strip())
                     for index, page in enumerate(document)]
    except (pymupdf.FileDataError, pymupdf.EmptyFileError, RuntimeError, ValueError) as exc:
        if isinstance(exc, PDFExtractionError):
            raise
        raise PDFExtractionError("Could not read this PDF. Check that it is a valid PDF file.") from exc
    if not any(page.text for page in pages):
        raise PDFExtractionError("No extractable text found. Scanned PDFs are not supported.")
    return pages
