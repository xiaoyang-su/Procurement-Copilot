"""Conservative deterministic calculations and display formatting."""

import re
from decimal import Decimal, InvalidOperation

from models import Quotation


def number(value: str | None) -> Decimal | None:
    if value is None:
        return None
    text = value.strip().replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    try:
        result = Decimal(text)
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def calculated_total(quote: Quotation) -> Decimal | None:
    values = [number(getattr(quote, field).value) for field in
              ("quantity", "unit_price", "shipping", "tax", "other_charges")]
    if any(value is None for value in values):
        return None
    quantity, unit_price, shipping, tax, other = values
    return quantity * unit_price + shipping + tax + other


def show(field) -> str:
    return field.value if field.value and field.value.strip() else "Not specified"


def money(value: Decimal | None, currency: str | None) -> str:
    return f"{currency} {value:,.2f}" if value is not None and currency else "Not specified"


def comparison_eligible(quotes: list[Quotation], confirmed: bool) -> bool:
    currencies = [show(q.currency).upper() for q in quotes]
    quantities = [number(q.quantity.value) for q in quotes]
    return (confirmed and len(quotes) == 3 and
            all(x != "NOT SPECIFIED" for x in currencies) and len(set(currencies)) == 1 and
            all(x is not None and x > 0 for x in quantities) and len(set(quantities)) == 1)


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
