# Procurement Copilot

A local Streamlit app for turning two or three supplier quotation PDFs into an evidence-backed purchasing decision. Compare prices and terms, save purchase requirements, and see which offers qualify. Ask a single question about costs, eligibility, and supporting PDF evidence, or correct an extracted value and review the updated decision.

Gemini on Google Vertex AI Express Mode extracts quotation fields, summarizes the comparison, and selects investigation tools. Python calculates prices, checks comparability, and evaluates the saved requirements. The buyer makes the final choice.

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

## Walk through a purchasing decision

1. Select **Load Sample Quotations** or upload two or three text-based PDFs, then click **Analyze Quotations**. **Supplier comparison** shows calculated totals, price ranks or ties, delivery, and warranty. Open **Ranking details** when the comparison flags pricing or scope discrepancies.
2. Expand **Procurement requirements (optional)** and enter products, minimum quantities, and a currency code. Use **Add product** for another row. Set any budget, delivery, and warranty limits, then click **Save requirements**. You can edit the saved requirements or use **Clear requirements** to return to the quote-only comparison.
3. Review **Procurement decision** for the recommendation and each supplier's `PASS`, `FAIL`, or `UNKNOWN` checks. Expand **Requirements details** for the reasons, PDF excerpts and page references, and labeled buyer corrections.
4. In **Ask about the quotations**, enter a question and click **Investigate**. Expand **Investigation trace** to see which tools ran and what they returned. For targeted questions, open **Quotation lookup modes** and select **Find evidence** or **Explain prices**.
5. Review the **AI procurement summary**, **Quotation terms**, and line items, or open **Source PDFs** to inspect page text and download the originals. Use **Edit extracted values** to change fields, source pages, or line items. **Save corrections** recalculates the comparison and decision, clears previous answers, and preserves the **Original AI extraction**. Click **Generate summary from current values** to refresh the summary.

### Demo with the included quotations

Save a minimum of **20** units each of `24-inch Full HD office monitor` and `Adjustable desktop monitor stand`. Enter `USD`, a maximum budget of `4100`, a maximum delivery time of `7` **Business days**, and a minimum warranty of `2` **Years**.

| Price rank | Supplier | Calculated total | Delivery | Warranty | Requirements result |
| --- | --- | ---: | --- | --- | --- |
| 1 | BluePeak Business Tech | USD 3,980.00 | 10 business days | 36 months | Fails delivery |
| 2 | Northstar Office Supply | USD 4,000.00 | 5 business days | 12 months | Fails warranty |
| 3 | Cedar Workplace Systems | USD 4,060.00 | 7 business days | 24 months | Passes all checks and is recommended |

Ask **“Which offer is cheapest, does it meet my delivery requirement, where is the proof, and which offer is recommended?”** The investigation can follow the lowest-price result to BluePeak's delivery check and the supporting excerpt on page 1 of `bluepeak.pdf`, then show Cedar's recommendation.

For a single lookup, ask **Find evidence** which page lists BluePeak's shipping charge (USD 40.00 on page 1), or ask **Explain prices** why Northstar costs USD 20.00 more than BluePeak (USD 240.00 less on line items and USD 260.00 more on shipping).

The [sample generator](scripts/generate_samples.py) recreates the demo PDFs in [`data/samples/`](data/samples/) when run as `.\.venv\Scripts\python.exe scripts/generate_samples.py`.

## How the workflow works

- **Extraction and evidence.** PyMuPDF reads PDF text by page. Gemini extracts supplier details, commercial terms, and product lines with page references into Pydantic schemas. The app matches selected values against the cited page and labels verified excerpts, missing values, and buyer corrections.
- **Totals and price ranking.** Python `Decimal` multiplies quantities by unit prices and adds shipping, tax, and other charges. Missing amounts appear as **Not specified**. Enter `0` for a stated zero charge. Price ranking checks for a shared currency, matching products and quantities, complete pricing, and agreement with any quoted totals.
- **Saved buyer requirements.** The form validates product rows, minimum quantities, currency, and optional limits and keeps the saved values for the current session. Warranty limits in years are stored in months, and delivery limits retain their business-day or calendar-day unit. Saving a change refreshes the decision using the current quotations.
- **Supplier eligibility and recommendation.** The decision engine checks product coverage, minimum quantities, currency, budget, delivery, warranty, and price comparability using verified PDF values and buyer corrections. It compares full order totals, flags quantities above the requested minimum, and identifies products outside the request for review. It recommends the lowest-cost comparable offer that passes the requirements when unresolved checks cannot change the result. It also reports ties, no eligible offer, and cases that need review.
- **Three-step procurement decision.** Initial Procurement Decision shows the deterministic recommendation. Click **Run Investigation** to check expedited delivery for competing offers. Revised Procurement Decision reports whether the initial recommendation stands, buyer review is required, or verified new evidence supports a simulated revision. Simulations leave saved quotation values intact. Changing the quotations, saved requirements, or buyer corrections clears the previous investigation.
- **Quotation Q&A.** The unified question form independently supports price facts, requirements checks, PDF evidence, document search, delivery verification, and correction simulation. Investigation runs allow up to eight model requests and twelve tool attempts, with a 100-second request timeout and automatic HTTP retries disabled.

## Project structure

- [`app.py`](app.py) renders the Streamlit workflow and manages the review session.
- [`pdf_parser.py`](procurement_copilot/pdf_parser.py), [`models.py`](procurement_copilot/models.py), and [`llm.py`](procurement_copilot/llm.py) handle page text, quotation schemas, Gemini extraction and summaries, and focused tool calls.
- [`comparison.py`](procurement_copilot/comparison.py) calculates prices and ranks comparable quotes. [`comparison_lookup.py`](procurement_copilot/comparison_lookup.py) supplies price facts, and [`evidence.py`](procurement_copilot/evidence.py) matches values to PDF excerpts.
- [`requirements.py`](procurement_copilot/requirements.py) validates buyer inputs, and [`requirements_form.py`](procurement_copilot/requirements_form.py) manages the Streamlit form and saved requirements. [`decision.py`](procurement_copilot/decision.py) evaluates each offer and selects the procurement outcome.
- [`investigation.py`](procurement_copilot/investigation.py) runs the Gemini tool loop and records its trace, using shared quotation IDs across price, requirements, and evidence lookups.
- [`quote_editor.py`](procurement_copilot/quote_editor.py) renders the correction form. [`corrections.py`](procurement_copilot/corrections.py) validates the draft and tracks corrected fields.
- [`scripts/`](scripts/) and [`data/samples/`](data/samples/) hold the demo generator and three sample quotations. [`evaluation/`](evaluation/) holds the labeled corpus, evaluation runner, and recorded results. [`tests/`](tests/) covers the Streamlit workflow and the underlying modules.

## Verification and evaluation

- **Automated tests.** The suite has 193 passing tests with mocked Gemini responses. Streamlit AppTest covers the three-step workflow, all four investigation outcomes, retry, and invalidation after input changes. The sample simulation recommends BluePeak at USD 3,980 after verifying whole-order expedited delivery, a difference of USD 80 from the initial Cedar recommendation.
- **Chrome verification.** A browser run with mocked Gemini checked the three-sample and two-PDF flows, the focused evidence and price lookups, and expandable details. Correcting missing shipping restored BluePeak's USD 3,980.00 total and first-place price rank.
- **Recorded live investigation.** Using the sample PDFs and verified extraction fixtures, Vertex AI Gemini (`gemini-3.8-flash`) found BluePeak's lowest calculated total, checked its eligibility using the returned supplier ID, verified its 10-business-day delivery on page 1, and surfaced Cedar's USD 4,060.00 recommendation. The investigation took 19.41 seconds in that run. [Week 3 live demonstration](PLAN.md#33--unified-investigative-agent-p1)
- **Recorded live evaluation.** On ten manually labeled fictional PDFs, a live Gemini run checked 148 field values, 148 page references, and seven comparison groups. It recorded zero confirmed extraction errors and zero ranking mismatches. Human review found zero unsupported statements among 28 reviewed summary statements. [Evaluation guide](evaluation/README.md) · [Recorded results](evaluation/results.json)

Run the automated suite from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

See [PLAN.md](PLAN.md) for milestones and the Week 3 checklist.
