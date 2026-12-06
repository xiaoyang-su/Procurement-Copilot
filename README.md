# Procurement Copilot

A local exploration prototype for comparing two or three text-based supplier quotation PDFs. It uses Gemini on Vertex AI Express Mode to extract structured fields and provide a short review summary. Python calculates totals. The fictional monitor quotations are included under `data/samples/`.

## Setup (Windows PowerShell)

Use Python 3.10 or newer and a Vertex AI Express Mode API key with access to the selected model. API calls may incur charges. From this project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create `.env` in the project folder with the following two lines, replacing the placeholder with your key. Keep `.env` private; do not put the key in `.env.example` or source control. Alternatively, set `GOOGLE_API_KEY` as an environment variable. Restart the app after changing `.env`. The default model is `gemini-2.5-flash`; you can change `GEMINI_MODEL` to another model available to your account that supports structured output.

```dotenv
GOOGLE_API_KEY=your_vertex_express_api_key_here
GEMINI_MODEL=gemini-2.5-flash
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

In the app, click **Load Sample Quotations** or upload two or three PDFs, then click **Analyze Quotations**. The comparison shows price ranks when the quotations qualify and lists the affected fields when ranking is unavailable. Open **Source evidence** to inspect the page text. To regenerate the demo PDFs in `data/samples/`, run `.\.venv\Scripts\python.exe scripts/generate_samples.py`.

Under **Ask about the quotations**, choose **Find evidence** to verify a field or **Explain prices** to check totals or ranking. Type your question, then press Enter or click **Ask**.

Use **Edit extracted values** to select a quotation, correct fields, or add and remove lines. Leave missing values blank and enter `0` for explicitly stated zero charges. Enter a source page for a corrected value after checking the PDF. **Save corrections** updates the comparison in the current session and preserves the **Original AI extraction** for review. Use **Generate summary from current values** after a correction. Selecting a different set of PDFs starts a new review.

Run tests with:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The app sends quotation text to Google Vertex AI and requires a real Express Mode API key; there is no mock mode in the product. Tests simulate API responses and do not validate live model accuracy.

The [evaluation guide](evaluation/README.md) describes the ten labeled PDFs, the comparison scenarios, and the recorded live Gemini run.

## Project structure

- `app.py` is the Streamlit entry point and manages the review session.
- `procurement_copilot/` contains PDF parsing, quotation models, Gemini calls, deterministic comparison, and the correction editor.
- `scripts/` generates the demo quotations in `data/samples/`.
- `evaluation/` contains the labeled quotation corpus, evaluation runner, and recorded results.
- `tests/` covers the app workflow and the underlying modules.

## Limitations

- Only text-based PDFs are supported; no scanned PDF OCR or arbitrary formats.
- Verify extracted values, AI page references, and the AI summary against the original quotations. A correction records a page reference when the user enters one.
- Totals are calculated only when quantity, unit price, shipping, tax, and other charges are all explicitly available. Missing is not treated as zero. A mismatch with a quoted total disables ranking.
- Price ranking requires the same specified currency, matching products and per-product quantities, and complete calculations that agree with any quoted totals. Delivery and warranty highlights compare only simple matching units. Review the underlying terms and conditions in the PDFs.
- The prototype handles single- and multi-line quotations. It does not model discounts, tiers, or complex taxes. Other terms may affect the decision.
- This is not an automated purchase or supplier-contact tool. Do not rely on the summary without human review.
