# PLAN.md — AI Procurement Decision Copilot

**Status:** Draft  
**Phase:** Berkeley YOU on AI + X Course MVP  
**Timeline:** 3 weeks, solo developer  
**Future:** Winter AI Engineer Portfolio Upgrade

## 1. Product Goal

Build an AI-powered procurement assistant that helps small-business buyers compare supplier quotations faster and with better evidence.

### Target User
A procurement manager or small-business owner comparing 2–3 suppliers for the same purchase.

### Pain Point
Supplier quotations use different PDF layouts and terminology. Comparing prices, delivery schedules, warranties, and terms manually is slow and error-prone.

### Core Value Proposition
Transform unstructured quotations into a standardized, evidence-backed comparison that supports human decision-making.

## 2. MVP User Journey

1. User opens the web app.
2. User uploads 2–3 supplier quotation PDFs.
3. AI extracts relevant fields into a structured schema.
4. Python normalizes and compares the extracted values.
5. UI displays a side-by-side comparison.
6. AI summarizes important differences and potential risks.
7. User can inspect source documents and review uncertain fields.

### Required Fields
- Supplier name
- Product / service description
- Quantity
- Unit price
- Total price
- Delivery estimate
- Warranty / support terms
- Quotation validity

Missing information must appear as **Not specified**, never as invented values.

## 3. MVP Scope

### Must Have
- PDF upload
- Text extraction from text-based PDFs
- LLM structured extraction
- Pydantic schema validation
- Side-by-side comparison table
- Deterministic price calculations
- Source document and page references
- Clear missing-data and uncertainty indicators
- Simple Streamlit interface
- Evaluation on representative examples

### Nice to Have
- Editable extracted fields
- User-defined comparison weights
- Downloadable comparison report
- Basic recommendation with explicit assumptions

### Out of Scope
- Scanned-document OCR pipeline
- Arbitrary website crawling
- ERP integrations
- Automated supplier negotiation
- Automatic purchasing
- Complex multi-agent orchestration
- Production authentication and billing

## 4. Technical Stack

- Python
- Streamlit
- PyMuPDF
- Pydantic
- LLM API with structured outputs
- Pandas
- pytest

Keep UI, extraction, normalization, and comparison logic separate.

## 5. Three-Week Implementation Plan

### Week 1 — Working End-to-End Prototype

- [x] Create repository and basic Streamlit app.
- [x] Prepare three realistic sample quotations.
- [x] Implement PDF text extraction.
- [x] Define `Quotation` and `LineItem` schemas.
- [x] Extract one quotation into structured JSON.
- [x] Display extracted fields.
- [x] Support three uploaded documents.
- [x] Generate the first comparison table.

**Milestone:** Upload three PDFs and view a usable comparison.

**Current exploration prototype:** Three synthetic monitor quotations, a Streamlit comparison interface, Vertex AI Gemini structured extraction and summary calls, and deterministic price calculations are implemented. A live Gemini test extracted all three samples, calculated the expected totals and returned a nonempty summary. The three-document UI flow was separately tested with simulated LLM responses; the live browser workflow and summary accuracy still need review. PDF parsing was tested with generated quotations and empty, malformed, and textless inputs.

### Week 2 — Product Reliability and Business Logic

- [x] Add field validation.
- [x] Calculate prices using deterministic Python code.
- [x] Add missing-field warnings.
- [x] Attach document/page references to extracted fields.
- [x] Add a basic comparison summary.
- [x] Allow users to correct extracted values.
- [x] Prepare at least 10 test quotations.
- [x] Record extraction errors and unsupported claims.

**Milestone:** Comparison results can be checked against source documents.

**Line-item verification:** The three monitor-and-stand PDFs were parsed and analyzed in Streamlit with simulated Gemini responses. Calculated totals were USD 3,980 for BluePeak, USD 4,060 for Cedar, and USD 4,000 for Northstar. Tests checked the lowest-total marker, per-line page references, missing values, and ranking safeguards. Week 3 also verified the updated samples with live Gemini through Streamlit AppTest.

**Week 2 verification:** The Streamlit tests covered restoring ranking after correcting omitted shipping, validating a complete draft, revising line items, and regenerating the summary. The separate [evaluation corpus](evaluation/README.md) contains ten manually labeled PDFs. The [live run](evaluation/results.json) checked 148 field values, 148 page-reference slots, and seven group rankings. Reviewers checked 28 summary statements. This run found zero extraction errors and zero unsupported summary statements.

### Week 3 — Evaluation and Demo Day

- [ ] Improve UI readability and visual hierarchy.
- [x] Add an example scenario accessible in one click.
- [x] Let buyers ask for the evidence behind a quoted value and return the source document, page, and relevant excerpt when available.
- [x] Explain how totals are calculated or why price ranking is unavailable, using the existing calculations and comparison rules.
- [x] Fix the reported browser issues with file selection, two-quote analysis, ranking, and question submission.
- [x] Show concise answers to quotation questions and make supporting PDF excerpts and cost details expandable.
- [ ] Measure extraction accuracy against manually labeled fields.
- [ ] Compare assisted and manual review time on a small test.
- [ ] Fix critical failure cases.
- [ ] Write README and known limitations.
- [ ] Prepare NABC and a two-minute demo.
- [x] Test a clean installation.

**Milestone:** A repeatable business workflow with measurable results.

**Verification:** A fresh Windows virtual environment installed `requirements.txt` from cached wheels, started the Streamlit app, and passed all 61 tests at that stage. A live Gemini run through Streamlit AppTest reproduced the totals and BluePeak's lowest-price ranking, cited page 1 for each shipping charge, and returned a summary consistent with the sample quotations.

The browser fixes passed all 105 tests. A local Chrome run with mocked Gemini responses verified the sample file rows, two-quote and three-quote rankings, switching between samples and uploads, clearing results when uploads are removed, and submitting both question modes with Enter and **Ask**.

The concise answer update passed all 105 tests and a 30-question AppTest replay with mocked Gemini selections. A separate replay covered a missing field alongside a verified field. Chrome verified that supporting details start collapsed, the PDF page is cited once per source, and Enter and **Ask** both submit in each mode.

## 6. Acceptance Criteria

The MVP is complete when:

- Three representative PDFs can be processed end-to-end.
- At least eight core fields are extracted or explicitly marked missing.
- Calculated totals are independently verified.
- Important claims link back to source documents/pages.
- At least 10 test documents have recorded extraction results.
- A complete demo works without manual code changes.
- The README documents setup, limitations, and evaluation.

Do not invent accuracy or time-saving figures. Report actual measurements.

## 7. Demo Storyboard

1. Introduce a buyer comparing three suppliers.
2. Show the original quotation PDFs.
3. Upload all three documents.
4. Reveal the normalized comparison table.
5. Highlight a non-obvious price or delivery difference.
6. Open the supporting source evidence.
7. Show the final review summary and evaluation results.

## 8. Business Value Measurement

Measure:
- Time to compare three quotations
- Field extraction accuracy
- Unsupported-claim count
- Number of missing terms correctly flagged
- Human corrections required

A small pilot is acceptable if its sample size and limitations are disclosed.

## 9. Risks and Fallbacks

**Risk:** PDFs have complex layouts.  
**Fallback:** Begin with text-based quotations and explicitly exclude scanned PDFs.

**Risk:** AI invents missing terms.  
**Fallback:** Require nullable fields and source evidence.

**Risk:** Product scope expands.  
**Fallback:** Keep the first version limited to one procurement category and one currency.

## 10. Winter Portfolio Upgrade

- Build a larger labeled evaluation dataset.
- Compare document extraction approaches.
- Add field-level evidence verification.
- Introduce asynchronous processing and persistent jobs.
- Add regression tests, tracing, latency and cost analysis.
- Evaluate robustness on unseen document layouts.
- Document architecture and trade-offs.

**Current rule:** Winter features are not part of the course MVP.
