"""Read-only comparison facts for a question about the current quotations."""

from decimal import Decimal
from uuid import uuid4

from .comparison import (
    CHARGE_FIELDS, RankingBlocker, calculated_total, line_subtotal, number, price_warnings,
    product_key, ranking_with_blockers,
)
from .models import ExtractedField, Quotation


PRICE_INTENTS = ("ranking", "lowest", "totals", "breakdown", "difference",
                 "difference_drivers", "charge", "blockers")
TOTAL_KINDS = ("calculated", "quoted", "both")
GROUP_INTENTS = ("ranking", "lowest", "blockers")
DIFFERENCE_INTENTS = ("difference", "difference_drivers")


def decimal_text(amount: Decimal | None) -> str | None:
    return format(amount, "f") if amount is not None else None


def field_amount(field: ExtractedField) -> dict:
    value = (field.value or "").strip() or None
    return {"value": value, "amount": decimal_text(number(value)), "page": field.page if value else None}


def cost_breakdown(quote: Quotation) -> dict:
    total = calculated_total(quote)
    quoted = field_amount(quote.quoted_total)
    issues = {field: reason for reason, field in price_warnings(quote, total)}
    status = issues.get("quoted_total")
    if status is None:
        status = "missing" if quoted["value"] is None else "unverified" if total is None else "matches"
    currency = (quote.currency.value or "").strip().upper()
    return {
        "currency": currency if currency not in {"", "NOT SPECIFIED"} else None,
        "line_items": [
            {
                "line_number": index,
                "description": item.description.value,
                "description_page": item.description.page,
                "quantity": field_amount(item.quantity),
                "unit_price": field_amount(item.unit_price),
                "calculated_subtotal": decimal_text(line_subtotal(item)),
            }
            for index, item in enumerate(quote.line_items, 1)
        ],
        "charges": {field: field_amount(getattr(quote, field)) for field in CHARGE_FIELDS},
        "calculated_total": decimal_text(total),
        "quoted_total": quoted,
        "quoted_total_status": status,
    }


def cost_difference(quote: dict, reference: dict) -> dict:
    """Subtract comparable amounts in the requested order."""
    def difference(amount, baseline):
        return decimal_text(Decimal(amount) - Decimal(baseline))

    baseline_lines = {product_key(line["description"]): line for line in reference["line_items"]}
    return {
        "quote_id": quote["quote_id"],
        "compare_to_quote_id": reference["quote_id"],
        "currency": quote["currency"],
        "line_items": [
            {
                "description": line["description"],
                "subtotal_difference": difference(
                    line["calculated_subtotal"],
                    baseline_lines[product_key(line["description"])]["calculated_subtotal"],
                ),
            }
            for line in quote["line_items"]
        ],
        "charges": {
            field: difference(record["amount"], reference["charges"][field]["amount"])
            for field, record in quote["charges"].items()
        },
        "total_difference": difference(quote["calculated_total"], reference["calculated_total"]),
    }


class ComparisonLookup:
    def __init__(self, named_quotes: list[tuple[str, Quotation]], *, quote_ids: list[str] | None = None):
        if quote_ids is None:
            scope = uuid4().hex
            quote_ids = [f"{scope}-q{index}" for index in range(1, len(named_quotes) + 1)]
        self._quotes = [quote for _, quote in named_quotes]
        self.catalog = [
            {"quote_id": quote_id, "supplier": quote.supplier.value, "file_name": name}
            for (name, quote), quote_id in zip(named_quotes, quote_ids, strict=True)
        ]
        self._indices = {entry["quote_id"]: index for index, entry in enumerate(self.catalog)}

    def _blocker_record(self, blocker: RankingBlocker) -> dict:
        record = {
            "reason": blocker.reason,
            "field": blocker.field,
            "detail": blocker.detail,
            "quote": self.catalog[blocker.quote_index] if blocker.quote_index is not None else None,
        }
        if blocker.product is not None:
            record["product"] = blocker.product
        if blocker.quantity is not None:
            record["quantity"] = decimal_text(blocker.quantity)
        if blocker.missing_quote_indices:
            record["missing_quotes"] = [self.catalog[index] for index in blocker.missing_quote_indices]
        return record

    def get_comparison_result(self, args):
        invalid = {"status": "invalid_arguments"}
        keys = ("quote_id", "compare_to_quote_id")
        if not isinstance(args, dict) or args.keys() - set(keys):
            return invalid
        selected = [args[key] for key in keys if key in args]
        if any(not isinstance(quote_id, str) or quote_id not in self._indices for quote_id in selected):
            return invalid
        if "compare_to_quote_id" in args and (
            "quote_id" not in args or args["compare_to_quote_id"] == args["quote_id"]
        ):
            return invalid

        return self._comparison_result(selected)

    def answer_price_question(self, args):
        invalid = {"status": "invalid_arguments"}
        if not isinstance(args, dict) or args.keys() - {"intent", "quote_ids", "charge", "total_kind"}:
            return invalid
        intent = args.get("intent")
        selected = args.get("quote_ids", [])
        if intent not in PRICE_INTENTS or not isinstance(selected, list):
            return invalid
        if any(not isinstance(quote_id, str) or quote_id not in self._indices for quote_id in selected):
            return invalid
        if len(selected) != len(set(selected)):
            return invalid
        if intent in GROUP_INTENTS and selected:
            return invalid
        if intent in DIFFERENCE_INTENTS and len(selected) != 2:
            return invalid
        if intent == "breakdown" and not selected:
            return invalid
        charge = args.get("charge")
        if intent == "charge":
            if charge not in CHARGE_FIELDS or len(selected) not in (1, 2):
                return invalid
        elif "charge" in args:
            return invalid
        total_kind = args.get("total_kind", "calculated")
        if total_kind not in TOTAL_KINDS or ("total_kind" in args and intent != "totals"):
            return invalid
        if intent == "totals" and not selected:
            selected = list(self._indices)

        result = self._comparison_result(selected, include_difference=intent in (*DIFFERENCE_INTENTS, "charge"))
        if intent == "lowest" and result["ranking_available"]:
            result["breakdowns"] = self._breakdowns([entry["quote_id"] for entry in result["ranked_groups"][0]])
        return result | {"intent": intent, "charge": charge, "total_kind": total_kind}

    def _breakdowns(self, selected):
        return [
            self.catalog[index] | cost_breakdown(self._quotes[index])
            for index in (self._indices[quote_id] for quote_id in selected)
        ]

    def _comparison_result(self, selected, *, include_difference=True):
        order, blockers = ranking_with_blockers(self._quotes)
        breakdowns = self._breakdowns(selected)
        return {
            "status": "ok",
            "ranking_available": order is not None,
            "ranked_groups": [[self.catalog[index] for index in group] for group in order] if order else None,
            "blockers": [self._blocker_record(blocker) for blocker in blockers],
            "breakdowns": breakdowns,
            "difference": cost_difference(*breakdowns)
            if include_difference and order is not None and len(breakdowns) == 2 else None,
        }
