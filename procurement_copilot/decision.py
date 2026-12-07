"""Evaluate saved buyer requirements against the current reviewed quotations."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from .comparison import CHARGE_FIELDS, calculated_total, money, number, price_warnings, product_key, show
from .corrections import ReviewedQuote
from .evidence import QuoteEvidence
from .models import Quotation
from .pdf_parser import PageText
from .requirements import DeliveryLimit, ProcurementRequirements, RequiredProduct, read_whole_number


CheckStatus = Literal["PASS", "FAIL", "UNKNOWN"]
DecisionStatus = Literal["recommended", "tie", "no_eligible_offer", "needs_review"]


@dataclass(frozen=True)
class SourceField:
    path: str
    value: str | None
    page: int | None
    excerpt: str | None
    corrected: bool

    @property
    def usable(self) -> bool:
        return (
            self.value is not None
            and product_key(self.value) not in {"", "not specified"}
            and (self.corrected or self.excerpt is not None)
        )


@dataclass(frozen=True)
class RequirementCheck:
    label: str
    status: CheckStatus
    reason: str
    sources: tuple[SourceField, ...] = ()


@dataclass(frozen=True)
class OfferDecision:
    supplier: str
    file_name: str
    checks: tuple[RequirementCheck, ...]
    price: RequirementCheck
    total: Decimal | None

    @property
    def eligibility(self) -> CheckStatus:
        statuses = {check.status for check in self.checks}
        if "FAIL" in statuses:
            return "FAIL"
        return "UNKNOWN" if "UNKNOWN" in statuses else "PASS"


@dataclass(frozen=True)
class DecisionResult:
    status: DecisionStatus
    reason: str
    offers: tuple[OfferDecision, ...]
    currency: str
    selected: tuple[int, ...] = ()
    blocking: tuple[int, ...] = ()


def lookup_source(lookup: QuoteEvidence, entry: dict, field: str, line: int | None = None) -> SourceField:
    args = {"quote_id": entry["quote_id"], "field": field}
    path = field
    if line is not None:
        args["line_id"] = entry["lines"][line]["line_id"]
        path = f"line_items[{line + 1}].{field}"
    source = lookup.get_quote_evidence(args)
    return SourceField(path, source["value"], source["page"], source["excerpt"], source["origin"] == "corrected")


def check_product(
    product: RequiredProduct,
    matches: list[tuple[SourceField, SourceField]],
    descriptions: tuple[SourceField, ...],
) -> RequirementCheck:
    label = f"Product · {product.description} (minimum {product.quantity:f})"
    sources = tuple(source for line in matches for source in line)
    if len(matches) > 1:
        return RequirementCheck(label, "UNKNOWN", "Multiple lines match this product. Confirm the order quantity.", sources)
    if matches:
        quantity = matches[0][1]
        amount = number(quantity.value) if quantity.usable else None
        if amount is None:
            return RequirementCheck(label, "UNKNOWN", "No verified or buyer-confirmed quantity.", sources)
        if amount >= product.quantity:
            excess = amount - product.quantity
            reason = f"{amount:f} offered."
            if excess:
                reason += f" {excess:f} above the requested minimum."
            return RequirementCheck(label, "PASS", reason, sources)
    if not descriptions or any(not source.usable for source in descriptions):
        return RequirementCheck(label, "UNKNOWN", "The product list is incomplete or unverified.", descriptions + sources)
    if matches:
        return RequirementCheck(label, "FAIL", f"{amount:f} offered. At least {product.quantity:f} required.", sources)
    return RequirementCheck(label, "FAIL", "This product is absent from the reviewed quotation lines.", descriptions)


def check_currency(source: SourceField, required: str) -> RequirementCheck:
    value = source.value or ""
    if not source.usable or re.fullmatch(r"[A-Za-z]{3}", value) is None:
        return RequirementCheck("Currency", "UNKNOWN", f"No verified or buyer-confirmed currency code. {required} required.", (source,))
    value = value.upper()
    if value != required:
        return RequirementCheck("Currency", "FAIL", f"{value} offered. {required} required.", (source,))
    return RequirementCheck("Currency", "PASS", f"{required} offered.", (source,))


def read_term(source: SourceField, units: str) -> tuple[int, str] | None:
    if not source.usable:
        return None
    match = re.fullmatch(rf"([0-9]+)\s+({units})", source.value, flags=re.IGNORECASE)
    if match is None:
        return None
    try:
        amount = read_whole_number(match[1])
    except ValueError:
        return None
    return amount, match[2].lower().removesuffix("s")


def check_delivery(source: SourceField, limit: DeliveryLimit) -> RequirementCheck:
    unit = limit.unit.replace("_", " ").removesuffix("s")
    term = read_term(source, "business days?|calendar days?")
    if term is None or term[1] != unit:
        return RequirementCheck("Delivery", "UNKNOWN", f"A delivery time in {unit}s is required for this check.", (source,))
    status = "PASS" if term[0] <= limit.days else "FAIL"
    return RequirementCheck("Delivery", status, f"{source.value} offered. Maximum {limit.days} {unit}s.", (source,))


def check_warranty(source: SourceField, minimum: int) -> RequirementCheck:
    term = read_term(source, "months?|years?")
    if term is None:
        return RequirementCheck("Warranty", "UNKNOWN", "A clear warranty period in months or years is required.", (source,))
    months = term[0] * 12 if term[1] == "year" else term[0]
    status = "PASS" if months >= minimum else "FAIL"
    return RequirementCheck("Warranty", status, f"{months} months offered. Minimum {minimum} months.", (source,))


def price_issue(quote: Quotation, total: Decimal | None, sources: tuple[SourceField, ...]) -> str | None:
    issues = {path: reason for reason, path in price_warnings(quote, total)}
    if issues:
        details = ", ".join(f"{path} ({reason})" for path, reason in issues.items())
        return f"Resolve pricing issues for {details}."
    unverified = ", ".join(
        source.path for source in sources
        if not source.usable and not (source.path == "quoted_total" and source.value is None)
    )
    if unverified:
        return f"No verified or buyer-confirmed value for {unverified}."
    if total is None:
        return "The full order total is unavailable."
    return None


def evaluate_offer(
    requirements: ProcurementRequirements, review: ReviewedQuote, lookup: QuoteEvidence, entry: dict,
) -> OfferDecision:
    def field(key, line=None):
        return lookup_source(lookup, entry, key, line)

    quote = review.quote
    lines = tuple(
        (field("description", index), field("quantity", index), field("unit_price", index))
        for index in range(len(quote.line_items))
    )
    by_product = defaultdict(list)
    for description, quantity, _ in lines:
        if description.usable:
            by_product[product_key(description.value)].append((description, quantity))
    required_keys = {product_key(product.description) for product in requirements.products}
    descriptions = tuple(line[0] for line in lines)
    products = tuple(
        check_product(product, by_product[product_key(product.description)], descriptions)
        for product in requirements.products
    )
    extras = tuple(line for key, matches in by_product.items() if key not in required_keys for line in matches)
    currency = check_currency(field("currency"), requirements.currency)
    total = calculated_total(quote)
    price_fields = (
        *(source for line in lines for source in line),
        *(field(key) for key in CHARGE_FIELDS),
        field("quoted_total"),
    )
    issue = price_issue(quote, total, price_fields)
    price_sources = currency.sources + price_fields
    checks = [*products, currency]
    if requirements.max_budget is not None:
        budget = money(requirements.max_budget, requirements.currency)
        if currency.status != "PASS":
            checks.append(RequirementCheck("Budget", "UNKNOWN", f"Confirm the order total in {requirements.currency}.", currency.sources))
        elif issue:
            checks.append(RequirementCheck("Budget", "UNKNOWN", issue, price_sources))
        else:
            status = "PASS" if total <= requirements.max_budget else "FAIL"
            checks.append(RequirementCheck(
                "Budget", status, f"{money(total, requirements.currency)} order total. Maximum {budget}.", price_sources,
            ))
    if requirements.max_delivery is not None:
        checks.append(check_delivery(field("delivery"), requirements.max_delivery))
    if requirements.minimum_warranty_months is not None:
        checks.append(check_warranty(field("warranty"), requirements.minimum_warranty_months))

    label = "Price comparability"
    scope_checks = (*products, currency)
    failed_scope = [check for check in scope_checks if check.status == "FAIL"]
    unresolved_scope = [check for check in scope_checks if check.status == "UNKNOWN"]
    unverified_descriptions = tuple(source for source in descriptions if not source.usable)
    if extras:
        extra_labels = [
            f"{description.value} (quantity {quantity.value})" if quantity.usable and number(quantity.value) is not None
            else f"{description.value} (quantity unconfirmed)"
            for description, quantity in extras
        ]
        price = RequirementCheck(
            label, "FAIL", f"Buyer review for products outside the request: {', '.join(extra_labels)}.",
            tuple(source for line in extras for source in line),
        )
    elif failed_scope:
        price = RequirementCheck(
            label, "FAIL", "The quotation differs from the requested scope or currency.",
            tuple(source for check in failed_scope for source in check.sources),
        )
    elif unresolved_scope or unverified_descriptions:
        price = RequirementCheck(
            label, "UNKNOWN", "Confirm the product list, quantities and currency before comparing totals.",
            unverified_descriptions + tuple(source for check in unresolved_scope for source in check.sources),
        )
    elif issue:
        price = RequirementCheck(label, "UNKNOWN", issue, price_sources)
    else:
        price = RequirementCheck(label, "PASS", f"{money(total, requirements.currency)} for the full order.", price_sources)
    return OfferDecision(show(quote.supplier), entry["file_name"], tuple(checks), price, total if price.status == "PASS" else None)


def evaluate_decision(
    requirements: ProcurementRequirements,
    items: list[tuple[str, list[PageText], ReviewedQuote]],
) -> DecisionResult:
    lookup = QuoteEvidence(items)
    offers = tuple(
        evaluate_offer(requirements, review, lookup, entry)
        for (_, _, review), entry in zip(items, lookup.catalog)
    )
    currency = requirements.currency
    if all(offer.eligibility == "FAIL" for offer in offers):
        return DecisionResult("no_eligible_offer", "Each offer fails at least one procurement requirement.", offers, currency)

    eligible = {
        index: offer.total for index, offer in enumerate(offers)
        if offer.eligibility == "PASS" and offer.total is not None
    }
    lowest = min(eligible.values(), default=None)
    blocking = tuple(
        index for index, offer in enumerate(offers)
        if index not in eligible and offer.eligibility != "FAIL" and offer.price.status != "FAIL"
        and (lowest is None or offer.total is None or offer.total <= lowest)
    )
    if blocking:
        return DecisionResult(
            "needs_review", "Open checks could change which offer is the lowest-cost compliant choice.",
            offers, currency, blocking=blocking,
        )
    if lowest is None:
        return DecisionResult("needs_review", "Review the order scope before choosing a supplier.", offers, currency)
    selected = tuple(index for index, total in eligible.items() if total == lowest)
    if len(selected) > 1:
        return DecisionResult("tie", "These fully compliant offers share the lowest comparable order total.", offers, currency, selected)
    return DecisionResult("recommended", "This offer meets the saved requirements and has the lowest comparable order total.", offers, currency, selected)
