"""Look up current quotation values and verify their references against PDF text."""

import re
from uuid import uuid4

from .comparison import NUMERIC_FIELDS, number
from .corrections import ReviewedQuote
from .models import LineItem, Quotation
from .pdf_parser import PageText


QUOTE_FIELDS = tuple(key for key in Quotation.model_fields if key != "line_items")
LINE_FIELDS = tuple(LineItem.model_fields)
MONEY_FIELDS = set(NUMERIC_FIELDS) - {"quantity"}

LABELS = {
    "supplier": ("supplier", "supplier name", "vendor"),
    "currency": ("currency", "quotation currency"),
    "shipping": ("shipping", "shipping cost", "shipping charge", "freight", "freight charge"),
    "tax": ("tax", "sales tax", "vat"),
    "other_charges": ("other charges", "other fees"),
    "quoted_total": ("total price", "quoted total", "quotation total", "total due", "grand total"),
    "delivery": ("delivery", "delivery estimate", "lead time"),
    "warranty": ("warranty",),
    "payment_terms": ("payment terms", "payment"),
    "validity": ("quotation valid until", "quote validity", "valid until", "offer expires"),
    "description": ("product", "product description", "item", "description"),
    "quantity": ("quantity", "qty", "order quantity"),
    "unit_price": ("unit price", "price each", "price per unit"),
}
FIELD_BY_LABEL = {label: key for key, labels in LABELS.items() for label in labels}
CURRENCIES_BY_SYMBOL = {"$": {"USD", "CAD", "AUD", "NZD", "SGD", "HKD"}, "€": {"EUR"}, "£": {"GBP"}}
MONETARY_AMOUNT = re.compile(r"(?:(?P<prefix>[A-Z]{3}|[$€£])\s*)?"
                             r"(?P<amount>[0-9][0-9,.]*)(?:\s*(?P<suffix>[A-Z]{3}))?", re.I)


def normalized(text):
    return " ".join(text.casefold().split())


def labeled_value(line):
    parts = re.split(r"[:：]", line.strip(), maxsplit=1)
    if len(parts) == 2:
        return FIELD_BY_LABEL.get(normalized(parts[0])), parts[1].strip()
    return None, ""


def value_matches(field, value, source, currency):
    amount = number(value) if field in NUMERIC_FIELDS else None
    if amount is None:
        return normalized(value) == normalized(source)
    if field in MONEY_FIELDS:
        match = MONETARY_AMOUNT.fullmatch(source)
        if match is None:
            return False
        for marker in (match["prefix"], match["suffix"]):
            if marker and currency and currency not in CURRENCIES_BY_SYMBOL.get(marker, {marker.upper()}):
                return False
        source = match["amount"]
    return number(source) == amount


def find_excerpt(page, field, value, currency, product=None):
    lines = page.text.splitlines(keepends=True)
    entries = [labeled_value(line) for line in lines]
    start, end = 0, len(lines)
    if field in LINE_FIELDS:
        starts = [
            index for index, (key, source) in enumerate(entries)
            if key == "description" and product and normalized(source) == normalized(product)
        ]
        if len(starts) != 1:
            return None
        start = starts[0]
        end = start + 1
        while end < len(lines) and (entries[end][0] in ("quantity", "unit_price") or not lines[end].strip()):
            end += 1

    matches = [index for index in range(start, end) if entries[index][0] == field]
    if len(matches) != 1:
        return None
    index = matches[0]
    if not value_matches(field, value, entries[index][1], currency):
        return None
    first = start if field in LINE_FIELDS else index
    return "".join(lines[first:index + 1]).rstrip("\r\n")


class QuoteEvidence:
    """One question's read-only view of the active session results."""

    def __init__(self, items: list[tuple[str, list[PageText], ReviewedQuote]]):
        scope = uuid4().hex
        self._quotes = {f"{scope}-q{index}": item for index, item in enumerate(items, 1)}
        self._lines = {
            quote_id: {f"{quote_id}-l{i + 1}": i for i in range(len(review.quote.line_items))}
            for quote_id, (_, _, review) in self._quotes.items()
        }
        self.catalog = [
            {
                "quote_id": quote_id,
                "supplier": review.quote.supplier.value,
                "file_name": name,
                "lines": [
                    {"line_id": line_id, "line_number": i + 1,
                     "description": review.quote.line_items[i].description.value}
                    for line_id, i in self._lines[quote_id].items()
                ],
            }
            for quote_id, (name, _, review) in self._quotes.items()
        ]

    def get_quote_evidence(self, args):
        invalid = {"status": "invalid_arguments"}
        if not isinstance(args, dict) or args.keys() - {"quote_id", "field", "line_id"}:
            return invalid
        quote_id, field, line_id = (args.get(key) for key in ("quote_id", "field", "line_id"))
        if not isinstance(quote_id, str) or quote_id not in self._quotes or not isinstance(field, str):
            return invalid
        name, pages, review = self._quotes[quote_id]
        record = review.quote
        index = None
        product = None
        if field in LINE_FIELDS:
            if not isinstance(line_id, str) or line_id not in self._lines[quote_id]:
                return invalid
            index = self._lines[quote_id][line_id]
            record = review.quote.line_items[index]
            product = record.description.value
        elif field not in QUOTE_FIELDS or "line_id" in args:
            return invalid

        field_value = getattr(record, field)
        value = (field_value.value or "").strip() or None
        currency = (review.quote.currency.value or "").strip().upper() or None
        pages_by_number = {page.page_number: page for page in pages}
        page = pages_by_number.get(field_value.page)
        excerpt = find_excerpt(page, field, value, currency, product) if page and value else None
        status = "verified" if excerpt else "missing_value" if value is None else "evidence_not_found"
        currency_page = pages_by_number.get(review.quote.currency.page)
        shown_currency = None
        if field in MONEY_FIELDS and number(value) is not None and currency and currency_page:
            if find_excerpt(currency_page, "currency", currency, None):
                shown_currency = currency
        return {
            "status": status,
            "quote_id": quote_id,
            "field": field,
            "value": value,
            "origin": "corrected" if (index, field) in review.corrected else "ai_extraction",
            "supplier": review.quote.supplier.value,
            "product": product,
            "line_number": index + 1 if index is not None else None,
            "currency": shown_currency,
            "file_name": name,
            "page": page.page_number if page else None,
            "excerpt": excerpt,
        }
