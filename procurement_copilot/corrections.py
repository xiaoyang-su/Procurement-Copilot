"""Validate a complete quotation draft before replacing the comparison inputs."""

import re
from dataclasses import dataclass, field

from .comparison import NUMERIC_FIELDS, number
from .models import ExtractedField, LineItem, Quotation


@dataclass
class ReviewedQuote:
    quote: Quotation
    corrected: set[tuple[int | None, str]] = field(default_factory=set)


def validate_draft(
    current: ReviewedQuote,
    values: dict[tuple[int | None, str], tuple[str, str]],
    line_indices: list[int],
    valid_pages: set[int],
) -> tuple[ReviewedQuote | None, dict[tuple[int | None, str], list[str]]]:
    reviewed = current.quote
    errors = {}
    corrected = set()

    def read_field(index, key, output_index):
        value_input, page_input = values[index, key]
        value = value_input.strip() or None
        page_text = page_input.strip()
        record = reviewed if index is None else (
            reviewed.line_items[index] if index < len(reviewed.line_items) else None
        )
        previous = getattr(record, key) if record is not None else None
        messages = []
        if value is not None and key in NUMERIC_FIELDS and number(value) is None:
            messages.append("Enter a non-negative number without units or currency symbols.")
        page = None
        if page_text:
            if not value:
                messages.append("Enter a value before supplying a source page.")
            # Compare to existing page numbers without converting unbounded input to int.
            if re.fullmatch(r"[0-9]+", page_text):
                page = next((p for p in valid_pages if str(p) == page_text.lstrip("0")), None)
            if page is None:
                messages.append("Enter a page number that exists in this quotation.")
        if messages:
            errors[index, key] = messages
        if previous and value == ((previous.value or "").strip() or None) and not page_text:
            result = previous
        else:
            result = ExtractedField(value=value, page=page)
        if (index, key) in current.corrected or previous is None or result != previous:
            corrected.add((output_index, key))
        return result

    quote_fields = {
        key: read_field(None, key, None) for key in Quotation.model_fields if key != "line_items"
    }
    lines = [
        LineItem(**{key: read_field(draft_index, key, index) for key in LineItem.model_fields})
        for index, draft_index in enumerate(line_indices)
    ]
    if errors:
        return None, errors
    return ReviewedQuote(Quotation(line_items=lines, **quote_fields), corrected), {}
