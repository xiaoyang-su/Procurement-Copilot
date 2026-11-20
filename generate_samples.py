"""Generate fictional text-based monitor quotations for the demo."""

from pathlib import Path
import pymupdf

SAMPLES = [
    ("northstar.pdf", "Northstar Office Supply", "165.00", "300.00", "0.00", "0.00", "3600.00", "5 business days", "12 months", "Net 30"),
    ("bluepeak.pdf", "BluePeak Business Tech", "172.00", "40.00", "0.00", "0.00", "3480.00", "10 business days", "36 months", "50% deposit; balance on delivery"),
    ("cedar.pdf", "Cedar Workplace Systems", "179.00", "0.00", "0.00", "0.00", "3580.00", "7 business days", "24 months", "Net 15"),
]


def generate_samples():
    directory = Path(__file__).resolve().parent / "data" / "samples"
    directory.mkdir(parents=True, exist_ok=True)
    for filename, supplier, price, shipping, tax, other, total, delivery, warranty, payment in SAMPLES:
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((55, 60), "SUPPLIER QUOTATION", fontsize=19)
            text = (f"Supplier: {supplier}\nQuote date: November 20, 2026\n"
                    f"Product: 24-inch Full HD office monitor\nQuantity: 20\nCurrency: USD\n"
                    f"Unit price: {price}\nShipping cost: {shipping}\nTax: {tax}\n"
                    f"Other charges: {other}\nTotal price: {total}\n\n"
                    f"Delivery: {delivery}\nWarranty: {warranty}\nPayment terms: {payment}\n"
                    "Quotation valid until: December 31, 2026\n\n"
                    "This is a fictional quotation created for demonstration purposes.")
            page.insert_textbox(pymupdf.Rect(55, 100, 550, 700), text, fontsize=12, lineheight=1.7)
            doc.save(directory / filename)


if __name__ == "__main__":
    generate_samples()
