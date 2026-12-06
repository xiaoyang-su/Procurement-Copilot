"""Conservative deterministic calculations and display formatting."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .models import ExtractedField, LineItem, Quotation

CHARGE_FIELDS = ("shipping", "tax", "other_charges")
NUMERIC_FIELDS = (*CHARGE_FIELDS, "quoted_total", "quantity", "unit_price")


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
    components.extend(number(getattr(quote, key).value) for key in CHARGE_FIELDS)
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


def product_key(description: str | None) -> str:
    return " ".join((description or "").casefold().split())


@dataclass(frozen=True)
class RankingBlocker:
    reason: str
    quote_index: int | None = None
    field: str | None = None
    detail: str | None = None
    product: str | None = None
    quantity: Decimal | None = None
    missing_quote_indices: tuple[int, ...] = ()


def scope_blockers(quotes: list[Quotation], confirmed: bool) -> list[RankingBlocker]:
    blockers = []
    if not confirmed:
        blockers.append(RankingBlocker("unconfirmed"))
    if len(quotes) != 3:
        blockers.append(RankingBlocker("quote_count"))

    currencies = {}
    products = defaultdict(list)
    complete_product_lists = set()
    for index, quote in enumerate(quotes):
        currency = (quote.currency.value or "").strip().upper()
        if currency in {"", "NOT SPECIFIED"}:
            blockers.append(RankingBlocker("missing", index, "currency"))
        else:
            currencies[index] = currency

        lines = defaultdict(list)
        if not quote.line_items:
            blockers.append(RankingBlocker("missing", index, "line_items"))
        for line, item in enumerate(quote.line_items, 1):
            description = product_key(item.description.value)
            quantity = number(item.quantity.value)
            if description:
                lines[description].append((line, item, quantity))
            else:
                blockers.append(RankingBlocker("missing", index, f"line_items[{line}].description"))
            quantity_path = f"line_items[{line}].quantity"
            if quantity is None:
                reason = "invalid" if (item.quantity.value or "").strip() else "missing"
                blockers.append(RankingBlocker(reason, index, quantity_path))
            elif quantity <= 0:
                blockers.append(RankingBlocker("nonpositive_quantity", index, quantity_path))

        if lines and sum(len(matches) for matches in lines.values()) == len(quote.line_items):
            complete_product_lists.add(index)
        for description, matches in lines.items():
            line, item, quantity = matches[0]
            if len(matches) > 1:
                quantity = None
                for duplicate_line, duplicate_item, _ in matches:
                    blockers.append(RankingBlocker(
                        "duplicate_product", index, f"line_items[{duplicate_line}].description",
                        duplicate_item.description.value,
                    ))
            products[description].append((index, line, item, quantity))

    if len(set(currencies.values())) > 1:
        blockers.extend(RankingBlocker("currency_mismatch", index, "currency", currency)
                        for index, currency in currencies.items())

    for matches in products.values():
        present = {index for index, _, _, _ in matches}
        missing = tuple(sorted(complete_product_lists - present))
        if missing:
            blockers.extend(
                RankingBlocker(
                    "product_mismatch", index, f"line_items[{line}].description", item.description.value,
                    product=item.description.value, missing_quote_indices=missing,
                )
                for index, line, item, _ in matches
            )
        quantities = [(index, line, item, quantity) for index, line, item, quantity in matches
                      if quantity is not None and quantity > 0]
        if len({quantity for _, _, _, quantity in quantities}) > 1:
            blockers.extend(
                RankingBlocker(
                    "quantity_mismatch", index, f"line_items[{line}].quantity",
                    f"{item.quantity.value} × {item.description.value}",
                    product=item.description.value, quantity=quantity,
                )
                for index, line, item, quantity in quantities
            )
    return blockers


def comparison_scope_matches(quotes: list[Quotation], confirmed: bool) -> bool:
    return not scope_blockers(quotes, confirmed)


def comparison_eligible(quotes: list[Quotation], confirmed: bool) -> bool:
    return ranking(quotes, confirmed) is not None


def price_warnings(quote: Quotation, total: Decimal | None) -> list[tuple[str, str]]:
    """Return displayable issues with stable field paths for evaluation."""
    warnings = []
    fields = [(key, getattr(quote, key)) for key in CHARGE_FIELDS]
    for index, item in enumerate(quote.line_items, 1):
        fields.extend((f"line_items[{index}].{key}", field) for key, field in item)
    if not quote.line_items:
        warnings.append(("missing", "line_items"))
    for path, field in fields:
        if not (field.value or "").strip():
            warnings.append(("missing", path))
        elif path.rsplit(".", 1)[-1] in NUMERIC_FIELDS and number(field.value) is None:
            warnings.append(("invalid", path))
    quoted = quote.quoted_total.value
    if quoted and quoted.strip():
        parsed = number(quoted)
        if parsed is None:
            warnings.append(("invalid", "quoted_total"))
        elif total is not None and parsed != total:
            warnings.append(("mismatch", "quoted_total"))
    return warnings


def ranking(quotes: list[Quotation], confirmed: bool) -> list[list[int]] | None:
    """Return groups of tied supplier indices, from lowest total to highest."""
    order, _ = ranking_with_blockers(quotes, confirmed)
    return order


def ranking_with_blockers(
    quotes: list[Quotation], confirmed: bool,
) -> tuple[list[list[int]] | None, list[RankingBlocker]]:
    totals = [calculated_total(quote) for quote in quotes]
    blockers = scope_blockers(quotes, confirmed)
    blockers.extend(
        RankingBlocker(reason, index, field)
        for index, (quote, total) in enumerate(zip(quotes, totals))
        for reason, field in price_warnings(quote, total)
    )
    if blockers:
        return None, list(dict.fromkeys(blockers))
    order = [[index for index, total in enumerate(totals) if total == price]
             for price in sorted(set(totals))]
    return order, []


def summary_rows(named_quotes: list[tuple[str, Quotation]]) -> list[dict]:
    def amount(value):
        return format(value, "f") if value is not None else None

    rows = []
    for name, quote in named_quotes:
        rows.append({
            **{key: show(field) for key, field in quote if key != "line_items"},
            "source_document": name,
            "calculated_total": amount(calculated_total(quote)),
            "line_items": [
                {**{key: show(field) for key, field in item},
                 "calculated_subtotal": amount(line_subtotal(item))}
                for item in quote.line_items
            ],
        })
    return rows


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
