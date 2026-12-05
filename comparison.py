"""Conservative deterministic calculations and display formatting."""

import re
from decimal import Decimal, InvalidOperation

from models import ExtractedField, LineItem, Quotation


def number(value: str | None) -> Decimal | None:
    if value is None:
        return None
    text = value.strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text):
        return None
    try:
        result = Decimal(text.replace(",", ""))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def line_subtotal(item: LineItem) -> Decimal | None:
    quantity = number(item.quantity.value)
    unit_price = number(item.unit_price.value)
    if quantity is None or unit_price is None:
        return None
    return quantity * unit_price


def calculated_total(quote: Quotation) -> Decimal | None:
    if not quote.line_items or any(not (item.description.value or "").strip() for item in quote.line_items):
        return None
    components = [line_subtotal(item) for item in quote.line_items]
    components.extend(number(field.value) for field in (quote.shipping, quote.tax, quote.other_charges))
    if any(value is None for value in components):
        return None
    return sum(components, Decimal(0))


def show(field: ExtractedField) -> str:
    return field.value if field.value and field.value.strip() else "Not specified"


def money(value: Decimal | None, currency: str | None) -> str:
    if value is None:
        return "Cannot calculate"
    whole, _, fraction = format(value, ",f").partition(".")
    amount = f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"
    return f"{currency} {amount}" if currency else amount


def item_quantities(quote: Quotation) -> dict[str, Decimal] | None:
    quantities = {}
    for item in quote.line_items:
        description = " ".join((item.description.value or "").casefold().split())
        quantity = number(item.quantity.value)
        if not description or description in quantities or quantity is None or quantity <= 0:
            return None
        quantities[description] = quantity
    return quantities or None


def comparison_scope_matches(quotes: list[Quotation], confirmed: bool) -> bool:
    if not confirmed or len(quotes) != 3:
        return False
    currencies = {(q.currency.value or "").strip().upper() for q in quotes}
    if len(currencies) != 1 or currencies & {"", "NOT SPECIFIED"}:
        return False
    quantities = [item_quantities(q) for q in quotes]
    return quantities[0] is not None and quantities[0] == quantities[1] == quantities[2]


def comparison_eligible(quotes: list[Quotation], confirmed: bool) -> bool:
    if not comparison_scope_matches(quotes, confirmed):
        return False
    for quote in quotes:
        total = calculated_total(quote)
        quoted = quote.quoted_total.value
        if total is None or (quoted and quoted.strip() and number(quoted) != total):
            return False
    return True


def term_leaders(quotes: list[Quotation], field: str, highest: bool) -> list[str]:
    """Rank only simple, identical units; retain other terms for human review."""
    pattern = r"\s*(\d+)\s+(business days?|calendar days?|days?|months?|years?)\s*"
    matches = [re.fullmatch(pattern, getattr(q, field).value or "", re.IGNORECASE) for q in quotes]
    if not all(matches):
        return []
    units = [match.group(2).lower().removesuffix("s") for match in matches]
    if len(set(units)) != 1:
        return []
    values = [int(match.group(1)) for match in matches]
    best = max(values) if highest else min(values)
    return [show(q.supplier) for q, value in zip(quotes, values) if value == best]
