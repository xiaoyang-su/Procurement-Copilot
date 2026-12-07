"""Regenerate the fictional PDF sources. Reference labels are kept separately."""

from pathlib import Path

import pymupdf

DIRECTORY = Path(__file__).resolve().parent / "pdfs"
MONITOR = "Display M24"
STAND = "Adjustable Stand S10"
HEADSET = "USB Headset H50"


def document(code, vendor, heading, sections, *, directory=None):
    with pymupdf.open() as pdf:
        for index, section in enumerate(sections, 1):
            page = pdf.new_page()
            page.draw_rect(pymupdf.Rect(0, 0, 595, 120), color=None, fill=(.08, .18, .28))
            page.insert_text((52, 53), vendor, fontname="hebo", fontsize=24, color=(1, 1, 1))
            page.insert_text((52, 89), heading if index == 1 else "Quotation terms",
                             fontsize=15, color=(1, 1, 1))
            section(page)
            page.draw_line((52, 765), (543, 765), color=(.65, .7, .75))
            page.insert_text((52, 790), f"Fictional quotation  |  {code.upper()}",
                             fontsize=10, color=(.24, .31, .38))
            page.insert_text((500, 790), f"{index} / {len(sections)}", fontsize=10)
        pdf.save((directory if directory is not None else DIRECTORY) / f"{code}.pdf", no_new_id=directory is not None)


def panel(page, heading, entries, y):
    page.insert_text((52, y), heading, fontname="hebo", fontsize=14, color=(.08, .29, .42))
    for offset, entry in enumerate(entries, 1):
        page.insert_text((52, y + 26 * offset), entry, fontsize=12)


def grid(currency, items, costs, terms):
    def draw(page):
        panel(page, "Pricing schedule", [f"Quotation currency: {currency}"], 165)
        columns = (65, 360, 448)
        for index, row in enumerate([("Catalog item", "Qty", "Unit price"), *items]):
            y = 232 + 32 * index
            fill = (.8, .88, .92) if index == 0 else (.94, .96, .97)
            page.draw_rect(pymupdf.Rect(52, y - 18, 543, y + 9), color=None, fill=fill)
            for x, value in zip(columns, row):
                page.insert_text((x, y), value, fontname="hebo" if index == 0 else "helv", fontsize=12)
        panel(page, "Charges and total", costs, 351)
        panel(page, "Commercial terms", terms, 521)
    return draw


def cards(currency, items, costs, terms):
    def draw(page):
        panel(page, "Item offer", [f"All amounts in {currency}"], 165)
        for index, (name, quantity, unit_price) in enumerate(items):
            top = 220 + 80 * index
            page.draw_rect(pymupdf.Rect(52, top, 543, top + 67), color=(.65, .76, .82))
            page.insert_text((65, top + 23), name, fontsize=13, fontname="hebo")
            page.insert_text((65, top + 48), f"Order quantity: {quantity}  |  Price each: {unit_price}", fontsize=12)
        panel(page, "Invoice amounts", costs, 402)
        panel(page, "Supplier terms", terms, 565)
    return draw


def letter(currency, price, costs, terms=()):
    def draw(page):
        panel(page, "To the Purchasing Team", [
            f"We offer 5 units of {HEADSET} at {currency} {price} per unit.",
            f"All charges on this quotation use {currency}.",
        ], 171)
        panel(page, "Your quotation", costs, 295)
        if terms:
            panel(page, "Commercial terms", terms, 490)
    return draw


def terms_page(terms):
    return lambda page: panel(page, "Delivery, coverage and payment", terms, 170)


def generate():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    document("a-pine", "Pine Office Systems", "QUOTATION / PRICING SCHEDULE", [grid(
        "USD", [(MONITOR, "10", "140.00"), (STAND, "10", "20.00")],
        ["Freight: 0.00", "Tax: 0.00", "Other charges: 0.00", "Quotation total: 1,600.00"],
        ["Delivery: 8 business days", "Warranty: 24 months", "Payment: Net 30", "Valid until: January 31, 2027"],
    )])
    document("b-marsh", "Marsh Business Supply", "QUOTATION / ITEM OFFER", [cards(
        "USD", [(STAND, "10", "18.00"), (MONITOR, "10", "138.00")],
        ["Shipping: 45.00", "Sales tax: 25.00", "Other charges: 0.00", "Total due: 1,630.00"],
        ["Lead time: 6 business days", "Warranty: 36 months", "Payment: Net 15", "Offer expires: February 10, 2027"],
    )])
    document("c-field", "Field Workplace Goods", "QUOTATION / PRICING SCHEDULE", [grid(
        "USD", [(MONITOR, "10", "145.00"), (STAND, "10", "16.00")],
        ["Freight: 10.00", "Tax: 0.00", "Other charges: 0.00", "Quotation total: 1,620.00"],
        ["Delivery: 4 business days", "Warranty: 12 months", "Payment: Net 30", "Valid until: February 15, 2027"],
    )])
    document("d-wren", "Wren Audio Supply", "QUOTE LETTER Q-D", [
        letter("USD", "42.00", ["Freight: 15.00", "Tax: 0.00", "Other charges: 0.00", "Total due: 225.00"]),
        terms_page(["Delivery: 3 business days", "Warranty: 18 months", "Payment: Net 30",
                    "Valid until: January 20, 2027"]),
    ])
    document("e-lark", "Lark Audio Supply", "QUOTE LETTER Q-E", [letter(
        "USD", "39.00", ["Other charges: 0.00", "Total due: 195.00"], ["Payment: Net 15"],
    )])
    document("f-robin", "Robin Audio Works", "QUOTATION / ITEM OFFER", [cards(
        "USD", [(HEADSET, "5", "44.00")],
        ["Shipping: 0.00", "Sales tax: 0.00", "Other charges: 0.00", "Total due: 220.00"],
        ["Lead time: 4 business days", "Warranty: 12 months", "Payment: Net 30", "Offer expires: January 22, 2027"],
    )])
    document("g-finch", "Finch Sound Goods", "QUOTE LETTER Q-G", [letter(
        "USD", "40.00", ["Freight: 10.00", "Tax: 0.00", "Other charges: 0.00", "Total due: 205.00"],
        ["Delivery: 5 business days", "Warranty: 12 months", "Payment: Net 30", "Valid until: January 28, 2027"],
    )])
    document("h-elm", "Elm Trade Supplies", "QUOTATION / PRICING SCHEDULE", [grid(
        "EUR", [(MONITOR, "10", "131.00"), (STAND, "10", "18.00")],
        ["Freight: 10.00", "Tax: 0.00", "Other charges: 0.00", "Quotation total: 1,500.00"],
        ["Delivery: 8 business days", "Warranty: 24 months", "Payment: Net 30", "Valid until: January 31, 2027"],
    )])
    document("i-oak", "Oak Workplace Gear", "QUOTATION / ITEM OFFER", [cards(
        "USD", [(MONITOR, "10", "139.00"), ("Fixed Stand S12", "10", "16.00")],
        ["Shipping: 5.00", "Sales tax: 0.00", "Other charges: 0.00", "Total due: 1,555.00"],
        ["Lead time: 7 business days", "Warranty: 12 months", "Payment: Net 30", "Offer expires: January 31, 2027"],
    )])
    document("j-ash", "Ash Office Products", "QUOTATION / PRICING SCHEDULE", [grid(
        "USD", [(MONITOR, "9", "136.00"), (STAND, "11", "17.00")],
        ["Freight: 15.00", "Tax: 0.00", "Other charges: 0.00", "Quotation total: 1,426.00"],
        ["Delivery: 5 business days", "Warranty: 12 months", "Payment: Net 30", "Valid until: January 31, 2027"],
    )])


if __name__ == "__main__":
    generate()
