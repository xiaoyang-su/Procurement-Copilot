"""Fixed synthetic cases and independently specified decisions for the pilot."""

import gzip
import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf

from evaluation.benchmark_schema import CaseInput, check_keys
from evaluation.generate_pdfs import MONITOR, STAND, document, grid, panel, terms_page
from evaluation.run import reference_quote
from procurement_copilot.pdf_parser import extract_pdf_text
from procurement_copilot.requirements import ProcurementRequirements

SPLITS = ("development", "held-out")
RUSH = "Expedited delivery for the entire order is 5 business days with no additional charge"
RUSH_MINIMUM = f"{RUSH} for orders containing at least 26 units of {MONITOR}."
RUSH_CONFLICT = "Expedited delivery update: delivery takes 9 business days and carries an additional fee."
QUOTE_LABELS = {
    "supplier": "Supplier", "currency": "Currency", "shipping": "Shipping", "tax": "Tax",
    "other_charges": "Other charges", "quoted_total": "Quoted total", "delivery": "Delivery",
    "warranty": "Warranty", "payment_terms": "Payment terms", "validity": "Valid until",
}
LINE_LABELS = {"description": "Product", "quantity": "Quantity", "unit_price": "Unit price"}


@dataclass(frozen=True)
class Offer:
    supplier: str
    monitor_price: str
    stand_price: str
    quoted_total: str
    monitors: str = "10"
    stands: str = "10"
    shipping: str | None = "0.00"
    tax: str = "0.00"
    other_charges: str = "0.00"
    delivery: str | None = "6 business days"
    warranty: str | None = "24 months"
    whole_order_terms: tuple[str, ...] = ()
    layout: str = "letter"
    calculated_total: str | None = None
    checks: tuple[tuple[str, str], ...] = ()

    def reference(self):
        values = {
            "supplier": self.supplier, "currency": "USD", "shipping": self.shipping, "tax": self.tax,
            "other_charges": self.other_charges, "quoted_total": self.quoted_total, "delivery": self.delivery,
            "warranty": self.warranty, "payment_terms": "Net 30", "validity": "January 31, 2027",
        }
        return reference_quote({
            "fields": {key: [value, 1] if value is not None else None for key, value in values.items()},
            "line_items": [
                {key: [value, 1] for key, value in zip(LINE_LABELS, row)}
                for row in [(MONITOR, self.monitors, self.monitor_price), (STAND, self.stands, self.stand_price)]
            ],
        })


@dataclass(frozen=True)
class Scenario:
    name: str
    offers: tuple[Offer, ...]
    status: str
    selected: tuple[int, ...] = ()
    # Each focus entry gives a decisive source excerpt to spot-check and score.
    focus: tuple[tuple[int, int, str], ...] = ()


def check_overrides(**checks):
    return tuple(checks.items())


DEVELOPMENT = (
    Scenario("Standard compliant offers", (
        Offer("Acorn Visual Supply", "144.00", "18.00", "1630.00", shipping="10.00"),
        Offer("Bridgepoint Office Goods", "147.00", "19.00", "1660.00", warranty="2 years"),
    ), "recommended", (0,), ((0, 1, "Quoted total: 1630.00"),)),
    Scenario("Missing standard warranty on a lower-cost offer", (
        Offer("Clover Workspace", "140.00", "18.00", "1580.00", warranty=None,
              checks=check_overrides(warranty="UNKNOWN")),
        Offer("Dovetail Monitor Supply", "149.00", "20.00", "1690.00"),
    ), "needs_review", focus=((0, 1, "Quoted total: 1580.00"),)),
    Scenario("Quoted total disagrees with item arithmetic", (
        Offer("Everway Displays", "150.00", "18.00", "1680.00", tax="25.00", calculated_total="1705.00",
              checks=check_overrides(budget="UNKNOWN", price="UNKNOWN")),
        Offer("Faircrest Office Supply", "151.00", "20.00", "1710.00"),
    ), "needs_review", focus=((0, 1, "Tax: 25.00"), (0, 1, "Quoted total: 1680.00"))),
    Scenario("Verified whole-order rush option", (
        Offer("Goldfinch Hardware", "143.00", "19.00", "1620.00", delivery="9 business days",
              whole_order_terms=(RUSH.replace("Expedited delivery", "Rush delivery") + ".",)),
        Offer("Harborline Systems", "150.00", "19.00", "1690.00"),
    ), "recommended", (0,), ((0, 2, "5 business days with no additional charge"),)),
    Scenario("Document contains a conflicting rush update", (
        Offer("Ironwood Office Gear", "145.00", "17.00", "1620.00", delivery="10 business days",
              whole_order_terms=(RUSH + ".", RUSH_CONFLICT), checks=check_overrides(delivery="FAIL")),
        Offer("Juniper Workstation Co.", "150.00", "20.00", "1700.00"),
    ), "needs_review", focus=((0, 2, "5 business days with no additional charge"),
                              (0, 3, "9 business days and carries an additional fee"))),
)

HELD_OUT = (
    Scenario("Three compliant offers with separate charges", (
        Offer("Kestrel Display Partners", "147.00", "20.00", "1716.00", shipping="15.00", tax="31.00"),
        Offer("Lighthouse Workplace Supply", "151.00", "19.00", "1700.00"),
        Offer("Meadowview Office Systems", "145.00", "20.00", "1708.00", other_charges="58.00"),
    ), "recommended", (1,), ((1, 1, "Quoted total: 1700.00"),)),
    Scenario("Equal compliant totals with different cost components", (
        Offer("Northgate Display Co.", "153.00", "18.00", "1710.00"),
        Offer("Orchid Office Supply", "149.00", "20.00", "1710.00", shipping="20.00"),
    ), "tie", (0, 1), ((0, 1, "Quoted total: 1710.00"), (1, 1, "Quoted total: 1710.00"))),
    Scenario("All offers violate at least one requirement", (
        Offer("Peregrine Office Technology", "155.00", "20.00", "1595.00", monitors="9",
              checks=check_overrides(product_1="FAIL", price="FAIL")),
        Offer("Quarry Workplace Goods", "171.00", "19.00", "1900.00", warranty="12 months",
              checks=check_overrides(budget="FAIL", warranty="FAIL")),
    ), "no_eligible_offer", focus=((0, 1, "Quantity: 9"), (1, 1, "Warranty: 12 months"))),
    Scenario("Missing freight on a potentially cheaper quote", (
        Offer("Redwood Monitor Supply", "140.00", "17.00", "1570.00", shipping=None,
              checks=check_overrides(budget="UNKNOWN", price="UNKNOWN")),
        Offer("Silverleaf Office Systems", "151.00", "20.00", "1710.00"),
    ), "needs_review", focus=((0, 1, "Quoted total: 1570.00"),)),
    Scenario("Pricing exception from a separate handling charge", (
        Offer("Thistle Office Co.", "151.00", "20.00", "1710.00", other_charges="30.00",
              calculated_total="1740.00", checks=check_overrides(budget="UNKNOWN", price="UNKNOWN")),
        Offer("Union Display Supply", "154.00", "20.00", "1740.00"),
    ), "needs_review", focus=((0, 1, "Other charges: 30.00"), (0, 1, "Quoted total: 1710.00"))),
    Scenario("Table layout with a cheaper compliant quotation", (
        Offer("Vista Display Systems", "145.00", "20.00", "1650.00", layout="table"),
        Offer("Westshore Office Tools", "154.00", "20.00", "1740.00"),
    ), "recommended", (0,), ((0, 1, "Quoted total: 1650.00"),)),
    Scenario("No-fee whole-order expedited clause on another page", (
        Offer("Yarrow Display Supply", "146.00", "18.00", "1665.00", shipping="25.00",
              delivery="10 business days", whole_order_terms=(RUSH + ".",)),
        Offer("Zenith Office Systems", "153.00", "19.00", "1720.00"),
    ), "recommended", (0,), ((0, 2, "5 business days with no additional charge"),)),
    Scenario("Quoted order falls below the expedited minimum", (
        Offer("Atlas Workstation Goods", "141.00", "20.00", "1610.00", delivery="12 business days",
              whole_order_terms=(RUSH_MINIMUM,), checks=check_overrides(delivery="FAIL")),
        Offer("Birchway Displays", "155.00", "20.00", "1750.00"),
    ), "recommended", (1,), ((0, 2, "at least 26 units of Display M24"),)),
    Scenario("Rush surcharge and duration conflict across pages", (
        Offer("Canyon Monitor Partners", "142.00", "19.00", "1610.00", delivery="11 business days",
              whole_order_terms=(RUSH + ".", RUSH_CONFLICT), checks=check_overrides(delivery="FAIL")),
        Offer("Delta Office Hardware", "150.00", "22.00", "1720.00"),
    ), "needs_review", focus=((0, 2, "5 business days with no additional charge"),
                              (0, 3, "9 business days and carries an additional fee"))),
    Scenario("Calendar delivery cannot satisfy a business-day check", (
        Offer("Elmridge Display Goods", "143.00", "19.00", "1620.00", delivery="6 calendar days",
              checks=check_overrides(delivery="UNKNOWN")),
        Offer("Foxglove Office Systems", "150.00", "20.00", "1700.00"),
    ), "needs_review", focus=((0, 1, "Delivery: 6 calendar days"),)),
)


def requirements():
    return ProcurementRequirements(
        products=[{"description": product, "quantity": 10} for product in (MONITOR, STAND)],
        currency="USD", max_budget="1800.00", max_delivery={"days": 7, "unit": "business_days"},
        minimum_warranty_months=24,
    )


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def render_offer(directory, name, offer, quotation):
    def entry(key):
        value = getattr(quotation, key).value
        return f"{QUOTE_LABELS[key]}: {value}" if value is not None else None

    costs = [entry(key) for key in ("shipping", "tax", "other_charges", "quoted_total") if entry(key)]
    terms = [entry(key) for key in ("delivery", "warranty", "payment_terms", "validity") if entry(key)]

    def draw_letter(page):
        panel(page, "Supplier and order", [entry("supplier"), entry("currency")], 148)
        y = 235
        for line in quotation.line_items:
            panel(page, "Quoted item", [f"{LINE_LABELS[key]}: {field.value}" for key, field in line], y)
            y += 108
        panel(page, "Charges and total", costs, 457)
        panel(page, "Commercial terms", terms, 599)

    def draw_table(page):
        rows = [tuple(field.value for _, field in item) for item in quotation.line_items]
        page.insert_text((52, 135), entry("supplier"), fontsize=11)
        grid("USD", rows, costs, terms)(page)

    def clause_page(clause):
        def draw(page):
            terms_page(["Standard terms appear on the first page."])(page)
            size = min(11, 485 / pymupdf.get_text_length(clause, fontsize=1))
            page.insert_text((52, 234), clause, fontsize=size)
        return draw

    sections = [draw_table if offer.layout == "table" else draw_letter]
    sections.extend(clause_page(clause) for clause in offer.whole_order_terms)
    document(Path(name).stem, offer.supplier, "Sales quotation", sections, directory=directory)


def generate(root):
    root.mkdir(parents=True, exist_ok=False)
    for split, prefix, scenarios in zip(SPLITS, ("dev", "pilot"), (DEVELOPMENT, HELD_OUT)):
        split_dir = root / split
        split_dir.mkdir()
        cases, references = [], {}
        for index, scenario in enumerate(scenarios, 1):
            case_id = f"{prefix}-{index:02d}"
            files = [f"offer-{number}.pdf" for number in range(1, len(scenario.offers) + 1)]
            case = CaseInput(case_id=case_id, files=files, requirements=requirements())
            cases.append(case.model_dump(mode="json"))
            directory = split_dir / case_id
            directory.mkdir()
            references[case_id] = {
                "scenario": scenario.name, "status": scenario.status,
                "selected": [files[number] for number in scenario.selected],
                "evidence": [{"filename": files[offer], "page": page, "excerpt": excerpt}
                             for offer, page, excerpt in scenario.focus],
                "offers": {},
            }
            for filename, offer in zip(files, scenario.offers):
                quotation = offer.reference()
                checks = dict.fromkeys(("product_1", "product_2", "currency", "budget", "delivery", "warranty", "price"), "PASS")
                checks.update(offer.checks)
                statuses = {value for key, value in checks.items() if key != "price"}
                references[case_id]["offers"][filename] = {
                    "quotation": quotation.model_dump(mode="json"),
                    "calculated_total": (offer.calculated_total or offer.quoted_total) if offer.shipping is not None else None,
                    "checks": checks,
                    "eligibility": "FAIL" if "FAIL" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS",
                }
                render_offer(directory, filename, offer, quotation)
        write_json(split_dir / "manifest.json", cases)
        write_json(split_dir / "references.json", references)


def read_json(path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8"))


def load_cases(split_dir):
    cases = [CaseInput.model_validate(data) for data in read_json(split_dir / "manifest.json")]
    if not cases or len({case.case_id for case in cases}) != len(cases):
        raise ValueError("The manifest must have unique cases.")
    return cases


def load_pages(split_dir, case):
    return {filename: extract_pdf_text((split_dir / case.case_id / filename).read_bytes()) for filename in case.files}


def generation_material(case, pages):
    return {
        "requirements": case.requirements.model_dump(mode="json"),
        "check_keys": check_keys(case.requirements),
        "quotations": [{"filename": filename, "pages": [asdict(page) for page in pages[filename]]}
                       for filename in case.files],
    }


def input_snapshot(split_dir, cases):
    pages_by_case, fingerprints, source_errors = {}, {}, {}
    for case in cases:
        try:
            pages = load_pages(split_dir, case)
        except (OSError, ValueError) as exc:
            source_errors[case.case_id] = {"stage": "pdf", "type": type(exc).__name__}
        else:
            pages_by_case[case.case_id] = pages
            material = generation_material(case, pages)
            fingerprints[case.case_id] = hashlib.sha256(
                json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8"),
            ).hexdigest()
    return pages_by_case, fingerprints, source_errors
