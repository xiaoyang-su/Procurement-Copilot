# Procurement Copilot

A local Streamlit app for turning two or three supplier quotation PDFs into an evidence-backed purchasing decision. Compare prices and terms, save purchase requirements, and see which offers qualify. Investigate whether an expedited delivery clause changes the recommendation, or ask a question about costs, eligibility, and supporting PDF evidence.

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
3. Review **Initial Procurement Decision** for the recommendation and each supplier's `PASS`, `FAIL`, or `UNKNOWN` checks. Expand **Requirements details** for the reasons, PDF excerpts and page references, and labeled buyer corrections.
4. Under **Agentic Investigation**, click **Run Investigation** when a cheaper or equally priced offer could qualify through expedited delivery. Inspect the PDF evidence and tool trace, then read **Revised Procurement Decision** for the retained recommendation, a simulated revision, or an issue for buyer review.
5. In **Ask about the quotations**, enter a question and click **Investigate**. Expand **Investigation trace** to see the tool calls and their results. For targeted questions, open **Quotation lookup modes** and select **Find evidence** or **Explain prices**.
6. Review the **AI procurement summary**, **Quotation terms**, and line items, or open **Source PDFs** to inspect page text and download the originals. Use **Edit extracted values** to change fields, source pages, or line items. **Save corrections** recalculates the comparison and decision, clears previous answers, and preserves the **Original AI extraction**. Click **Generate summary from current values** to refresh the summary.

### Demo with the included quotations

Save a minimum of **20** units each of `24-inch Full HD office monitor` and `Adjustable desktop monitor stand`. Enter `USD`, a maximum budget of `4100`, a maximum delivery time of `7` **Business days**, and a minimum warranty of `2` **Years**.

| Price rank | Supplier | Calculated total | Delivery | Warranty | Requirements result |
| --- | --- | ---: | --- | --- | --- |
| 1 | BluePeak Business Tech | USD 3,980.00 | 10 business days | 36 months | Fails delivery |
| 2 | Northstar Office Supply | USD 4,000.00 | 5 business days | 12 months | Fails warranty |
| 3 | Cedar Workplace Systems | USD 4,060.00 | 7 business days | 24 months | Passes all checks and is recommended |

Click **Run Investigation** to search BluePeak's PDF for a qualifying expedited option. The bundled BluePeak quote states standard delivery of 10 business days. For a worked example where a clause changes the decision, see `pilot-07` in the [recorded benchmark results](evaluation/README.md#recorded-pilot-results).

In the quotation Q&A, ask **“Which offer is cheapest, does it meet my delivery requirement, where is the proof, and which offer is recommended?”** The investigation can follow the lowest-price result to BluePeak's delivery check and the supporting excerpt on page 1 of `bluepeak.pdf`, then show Cedar's recommendation.

For a single lookup, ask **Find evidence** which page lists BluePeak's shipping charge (USD 40.00 on page 1), or ask **Explain prices** why Northstar costs USD 20.00 more than BluePeak (USD 240.00 less on line items and USD 260.00 more on shipping).

The [sample generator](scripts/generate_samples.py) recreates the demo PDFs in [`data/samples/`](data/samples/) when run as `.\.venv\Scripts\python.exe scripts/generate_samples.py`.

## How the workflow works

- **Extraction and evidence.** PyMuPDF reads PDF text by page. Gemini extracts supplier details, commercial terms, and product lines with page references into Pydantic schemas. The app matches selected values against the cited page and labels verified excerpts, missing values, and buyer corrections.
- **Totals and price ranking.** Python `Decimal` multiplies quantities by unit prices and adds shipping, tax, and other charges. Missing amounts appear as **Not specified**. Enter `0` for a stated zero charge. Price ranking checks for a shared currency, matching products and quantities, complete pricing, and agreement with any quoted totals.
- **Saved buyer requirements.** The form validates product rows, minimum quantities, currency, and optional limits and keeps the saved values for the current session. Warranty limits in years are stored in months, and delivery limits retain their business-day or calendar-day unit. Saving a change refreshes the decision using the current quotations.
- **Supplier eligibility and recommendation.** The decision engine checks product coverage, minimum quantities, currency, budget, delivery, warranty, and price comparability using verified PDF values and buyer corrections. It compares full order totals, flags quantities above the requested minimum, and identifies products outside the request for review. It recommends the lowest-cost comparable offer that passes the requirements when unresolved checks cannot change the result. It also reports ties, no eligible offer, and cases that need review.
- **Delivery investigation and revised decision.** The agent searches the source PDFs of competing offers that pass the other requirements. The verifier checks whole-order scope, timing, fees, any minimum quantity, and competing terms across pages. The app records whether it found new evidence, found no material evidence, encountered conflicting terms, or could not complete the investigation. Verified terms are applied to temporary quote copies and evaluated by the same decision engine. The revised view shows the proposed delivery terms, source page, and any price difference. Saved quotation values change through the buyer's correction form.
- **Quotation Q&A.** The unified question form independently supports price facts, requirements checks, PDF evidence, document search, delivery verification, and correction simulation. Investigation runs allow up to eight model requests and twelve tool attempts, with a 100-second request timeout and automatic HTTP retries disabled.

## Project structure

- [`app.py`](app.py) renders the Streamlit workflow and manages the review session.
- [`pdf_parser.py`](procurement_copilot/pdf_parser.py), [`models.py`](procurement_copilot/models.py), and [`llm.py`](procurement_copilot/llm.py) handle page text, quotation schemas, Gemini extraction and summaries, and focused tool calls.
- [`comparison.py`](procurement_copilot/comparison.py) calculates prices and ranks comparable quotes. [`comparison_lookup.py`](procurement_copilot/comparison_lookup.py) supplies price facts, and [`evidence.py`](procurement_copilot/evidence.py) matches values to PDF excerpts.
- [`requirements.py`](procurement_copilot/requirements.py) validates buyer inputs, and [`requirements_form.py`](procurement_copilot/requirements_form.py) manages the Streamlit form and saved requirements. [`decision.py`](procurement_copilot/decision.py) evaluates each offer and selects the procurement outcome.
- [`investigation.py`](procurement_copilot/investigation.py) runs the Gemini tool loop, searches quotation pages, verifies expedited terms, and simulates revisions with the decision engine. It records traces using shared quotation IDs across tools.
- [`quote_editor.py`](procurement_copilot/quote_editor.py) renders the correction form. [`corrections.py`](procurement_copilot/corrections.py) validates the draft and tracks corrected fields.
- [`scripts/`](scripts/) and [`data/samples/`](data/samples/) hold the demo generator and three sample quotations. [`evaluation/run.py`](evaluation/run.py) runs the original extraction, ranking, and summary evaluation.
- [`evaluation/benchmark.py`](evaluation/benchmark.py) generates, runs, and scores the paired benchmark. [`benchmark_cases.py`](evaluation/benchmark_cases.py) builds the PDFs and reference labels, [`benchmark_schema.py`](evaluation/benchmark_schema.py) defines the shared inputs and outputs, [`benchmark_methods.py`](evaluation/benchmark_methods.py) runs the three workflows, and [`benchmark_scoring.py`](evaluation/benchmark_scoring.py) scores decisions and citations. [`evaluation/pilot/`](evaluation/pilot/) holds the archived runs, scores, and evidence review.
- [`tests/`](tests/) covers the Streamlit workflow, decision and investigation logic, and benchmark generation, execution, and scoring.

## Verification and evaluation

- **Automated tests.** All 202 tests pass. Streamlit AppTest covers the initial recommendation, the four investigation outcomes, retries, and refreshing the decision after input changes. In a test fixture with an added whole-order expedited clause, the simulated recommendation shifts from Cedar at USD 4,060 to BluePeak at USD 3,980. Benchmark tests check reference calculations, shared extraction, missing fields, and citation scoring.
- **Chrome verification.** A browser run with mocked Gemini checked the three-sample and two-PDF flows, the focused evidence and price lookups, and expandable details. Correcting missing shipping restored BluePeak's USD 3,980.00 total and first-place price rank.
- **Recorded live investigation.** Using the sample PDFs and verified extraction fixtures, Vertex AI Gemini (`gemini-3.8-flash`) found BluePeak's lowest calculated total, checked its eligibility using the returned supplier ID, verified its 10-business-day delivery on page 1, and surfaced Cedar's USD 4,060.00 recommendation. The investigation took 19.41 seconds in that run. [Week 3 live demonstration](PLAN.md#33--unified-investigative-agent-p1)
- **Recorded live evaluation.** On ten manually labeled fictional PDFs, a live Gemini run checked 148 field values, 148 page references, and seven comparison groups. It recorded zero confirmed extraction errors and zero ranking mismatches. Human review found zero unsupported statements among 28 reviewed summary statements. [Evaluation guide](evaluation/README.md) · [Recorded results](evaluation/results.json)

Run the automated suite from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### Paired procurement benchmark

The benchmark generates five development cases and ten held-out cases, each with two or three synthetic USD quotations for office monitors and stands. All three methods receive the same case requirements and source text and use the same Gemini model. A asks Gemini to complete the whole case in one request. B uses Gemini extraction with fixed field recovery and deterministic Python pricing and eligibility checks. C starts from B's exact result and runs delivery investigation when a competing offer could change the decision.

The recorded `gemini-3.8-flash` pilot completed all 30 held-out method runs across ten cases and 21 quotations. Every output received a case-level evidence review.

| Held-out metric | A · Direct LLM | B · Structured workflow | C · Workflow + investigation |
| --- | ---: | ---: | ---: |
| Correct extracted fields | 336/336 | 336/336 | 336/336 |
| Correct calculated totals | 20/21 | 21/21 | 21/21 |
| Correct offer eligibility | 20/21 | 19/21 | 20/21 |
| Correct final decisions | 9/10 | 7/10 | 9/10 |
| Correct abstentions | 4/5 | 4/5 | 5/5 |
| Decisive evidence covered | 13/14 | 10/14 | 14/14 |
| Median case latency | 29.29 s | 11.88 s | 14.74 s |
| Model requests attributed to each method | 10 | 21 | 30 |
| Reported tokens attributed to each method | 90,944 | 53,004 | 77,266 |

The per-method figures include extraction for both B and C. The pilot used 40 API requests and 168,210 reported tokens with shared extraction counted once.

C improved two decisions over B and left the other eight unchanged. In `pilot-07`, a verified five-business-day whole-order clause on page 2 shifted the simulated recommendation to an offer that was USD 55 cheaper. In `pilot-09`, conflicting expedited terms led to buyer review. In `pilot-08`, the quoted quantity fell below the expedited minimum and the initial recommendation stood. [Recorded benchmark and reproduction guide](evaluation/README.md#week-3-paired-procurement-benchmark)

Regenerate the PDFs and rescore the archived responses without making new API calls. [Raw responses and tool traces](evaluation/pilot/held-out-run.json.gz) · [Archived scores](evaluation/pilot/held-out-score.json) · [Evidence review](evaluation/pilot/held-out-reviews.json)

```powershell
.\.venv\Scripts\python.exe -m evaluation.benchmark generate --output output/benchmark-corpus
.\.venv\Scripts\python.exe -m evaluation.benchmark score --corpus output/benchmark-corpus --split held-out --run evaluation/pilot/held-out-run.json.gz --reviews evaluation/pilot/held-out-reviews.json --output output/recorded-pilot-score.json
```

See [PLAN.md](PLAN.md) for milestones and the Week 3 checklist.
