# Procurement Copilot

A local Streamlit app for comparing two or three supplier quotations. Load text-based PDFs, compare prices and terms, and trace a value back to its source. Gemini on Google Vertex AI Express Mode extracts quotation fields and summarizes the comparison. Python calculates line subtotals and totals, checks comparability, and ranks eligible offers.

## Setup (Windows PowerShell)

Use Python 3.10 or newer and a Vertex AI Express Mode API key. Install the dependencies from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Set `GOOGLE_API_KEY` in your environment or in a local `.env` file. `GEMINI_MODEL` defaults to `gemini-2.5-flash`. Set it to select another model with structured output and function calling. The app sends quotation text to Google Vertex AI for analysis.

```dotenv
GOOGLE_API_KEY=your_vertex_express_api_key_here
GEMINI_MODEL=gemini-2.5-flash
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

## Walk through a comparison

1. On **Compare supplier quotations**, select **Load Sample Quotations** or upload two or three PDFs. Check the selected files and click **Analyze Quotations**. Changing the selection starts a new review.
2. Read **Supplier comparison** for calculated totals with currency, price ranks and ties, delivery, and warranty. The cards sit side by side on desktop and stack on narrow screens. When price ranking is unavailable, the overview shows the main reasons and **Ranking details** lists the affected fields.
3. Use **Ask about the quotations** directly below the comparison. Choose a mode, enter a question, and press Enter or click **Ask**. The answer appears first, with excerpts or cost details available to expand.
4. Review the **AI procurement summary**, then expand **Quotation terms** or a supplier's line items for current values and page references. Under **Source PDFs**, inspect the extracted text by page or download the original file.
5. Turn on **Edit extracted values** to select a quote, update its fields and source pages, or add and remove product lines. **Save corrections** recalculates totals and ranking, marks corrected values, and keeps the **Original AI extraction** available. The previous summary is marked out of date. Click **Generate summary from current values** to refresh it.

### Questions to try with the samples

| Mode | Example | What the app shows |
| --- | --- | --- |
| **Find evidence** | Which page lists BluePeak's shipping charge? | USD 40.00, `bluepeak.pdf` page 1, and a matching excerpt under **View PDF excerpt**. |
| **Explain prices** | Why does Northstar cost more than BluePeak? | Northstar costs USD 20.00 more. Its line items cost USD 240.00 less and shipping costs USD 260.00 more. **View cost details** shows the individual differences. |

The included monitor-and-stand quotes produce these calculated totals.

| Rank | Supplier | Calculated total | Delivery | Warranty |
| --- | --- | ---: | --- | --- |
| 1 | BluePeak Business Tech | USD 3,980.00 | 10 business days | 36 months |
| 2 | Northstar Office Supply | USD 4,000.00 | 5 business days | 12 months |
| 3 | Cedar Workplace Systems | USD 4,060.00 | 7 business days | 24 months |

The [sample generator](scripts/generate_samples.py) recreates the demo PDFs in [`data/samples/`](data/samples/) when run as `.\.venv\Scripts\python.exe scripts/generate_samples.py`.

## How the comparison works

- **Extraction and evidence.** PyMuPDF extracts text by page. Gemini returns Pydantic-validated supplier details, commercial terms, and product lines with page references. **Find evidence** uses Gemini to select a quotation and field, then searches the cited PDF page for matching text. Answers distinguish verified excerpts, missing values, and human corrections.
- **Totals and ranking.** Python `Decimal` multiplies each quantity by its unit price, sums the line subtotals, and adds shipping, tax, and other charges. Missing amounts stay **Not specified**. Enter `0` in the editor for a stated zero charge. Ranking requires a shared currency, matching products and quantities, complete pricing, and agreement with any supplied quoted totals. The overview groups ranking blockers such as a currency mismatch or omitted shipping. Delivery and warranty highlights use comparable stated units.
- **Price answers and summaries.** Gemini selects the relevant suppliers and price facts for **Explain prices**. The app presents calculated or quoted totals, a charge, a cost breakdown, price differences, a ranking, or its blockers from the current comparison. The separate AI summary describes the trade-offs in the comparison data.

## Project structure

- [`app.py`](app.py) renders the Streamlit workflow and manages the review session.
- [`pdf_parser.py`](procurement_copilot/pdf_parser.py), [`models.py`](procurement_copilot/models.py), and [`llm.py`](procurement_copilot/llm.py) handle page text, quotation schemas, and Gemini extraction, summary, and tool calls.
- [`comparison.py`](procurement_copilot/comparison.py) calculates prices and ranking. [`comparison_lookup.py`](procurement_copilot/comparison_lookup.py) supplies price facts to the question area. [`evidence.py`](procurement_copilot/evidence.py) matches selected values to PDF excerpts.
- [`quote_editor.py`](procurement_copilot/quote_editor.py) renders the correction form. [`corrections.py`](procurement_copilot/corrections.py) validates the draft and tracks corrected fields.
- [`scripts/`](scripts/) and [`data/samples/`](data/samples/) hold the demo generator and three sample quotations. [`evaluation/`](evaluation/) holds the labeled corpus, evaluation runner, and recorded results. [`tests/`](tests/) covers the Streamlit workflow and the underlying modules.

## Verification and evaluation

- **Automated tests.** The suite has 105 passing tests with mocked Gemini responses. It covers parsing, extraction, evidence lookup, price calculations, ranking and ties, and the Streamlit workflow, including correction and summary refresh.
- **Chrome verification.** The three-sample and two-PDF upload flows, both question modes, and expandable supporting details passed with mocked Gemini. Fixing missing shipping restored BluePeak's USD 3,980.00 total and first-place rank and marked the previous summary out of date. The initial and analyzed layouts were checked at 1440 × 900, 1024 × 768, and 390 × 844, plus desktop at 125% zoom.
- **Recorded live evaluation.** On ten manually labeled fictional PDFs, a live Gemini run checked 148 field values, 148 page references, and seven comparison groups. It recorded zero confirmed extraction errors and zero ranking mismatches. Human review found zero unsupported statements among 28 reviewed summary statements. [Evaluation guide](evaluation/README.md) · [Recorded results](evaluation/results.json)

Run the automated suite from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

See [PLAN.md](PLAN.md) for milestones and the Week 3 checklist.
