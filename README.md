# Procurement Copilot

This first slice lets a buyer upload one text-based PDF quotation and inspect extracted text by page. Structured field extraction and supplier comparison are planned, but not implemented yet.

Install Python dependencies with `python -m pip install -r requirements.txt`, then run `streamlit run app.py`. Run the tests with `python -m pytest`.

Scanned and password-protected PDFs are not supported. PDF text extraction can lose layout or reading order, so verify the original document.
