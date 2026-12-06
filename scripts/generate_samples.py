"""Generate fictional text-based monitor and stand quotations for the demo."""

from pathlib import Path
import pymupdf

SAMPLES = [
    ("northstar.pdf", "Northstar Office Supply", "165.00", "20.00", "300.00", "4000.00",
     "5 business days", "12 months", "Net 30"),
    ("bluepeak.pdf", "BluePeak Business Tech", "172.00", "25.00", "40.00", "3980.00",
     "10 business days", "36 months", "50% deposit; balance on delivery"),
    ("cedar.pdf", "Cedar Workplace Systems", "179.00", "24.00", "0.00", "4060.00",
     "7 business days", "24 months", "Net 15"),
]


def generate_samples():
    directory = Path(__file__).resolve().parent.parent / "data" / "samples"
    directory.mkdir(parents=True, exist_ok=True)
    for filename, supplier, monitor_price, stand_price, shipping, total, delivery, warranty, payment in SAMPLES:
        items = [
            ("24-inch Full HD office monitor", monitor_price),
            ("Adjustable desktop monitor stand", stand_price),
        ]
        if filename == "northstar.pdf":
            items.reverse()
        line_items = "\n\n".join(
            f"Product: {product}\nQuantity: 20\nUnit price: {price}" for product, price in items
        )
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((55, 60), "SUPPLIER QUOTATION", fontsize=19)
            text = (f"Supplier: {supplier}\nQuote date: November 20, 2026\nCurrency: USD\n\n"
                    f"{line_items}\n\nShipping cost: {shipping}\nTax: 0.00\n"
                    f"Other charges: 0.00\nTotal price: {total}\n\n"
                    f"Delivery: {delivery}\nWarranty: {warranty}\nPayment terms: {payment}\n"
                    "Quotation valid until: December 31, 2026\n\n"
                    "This is a fictional quotation created for demonstration purposes.")
            remaining = page.insert_textbox(pymupdf.Rect(55, 100, 550, 700), text, fontsize=12, lineheight=1.7)
            if remaining < 0:
                raise ValueError(f"Quotation text does not fit in {filename}")
            doc.save(directory / filename)


if __name__ == "__main__":
    generate_samples()
