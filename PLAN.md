# PLAN.md — AI Procurement Decision Copilot

**Status:** Draft  
**Phase:** Berkeley YOU on AI + X Course MVP  
**Timeline:** 3 weeks, solo developer  
**Future:** Winter AI Engineer Portfolio Upgrade

## 1. Product Goal

Build an AI-powered procurement assistant that helps small-business buyers compare supplier quotations, evaluate them against explicit procurement requirements, and make evidence-backed supplier decisions.

### Target User
A procurement manager or small-business owner comparing 2–3 suppliers for the same purchase.

### Pain Point
Supplier quotations use different PDF layouts and terminology. Comparing prices, delivery schedules, warranties, and terms manually is slow and error-prone.

### Core Value Proposition
Transform unstructured quotations into a standardized, evidence-backed comparison and requirements-aware recommendation, with human review and bounded AI investigation of uncertain findings.

## 2. MVP User Journey

1. User opens the web app.
2. User uploads 2–3 supplier quotation PDFs and optionally enters structured procurement requirements.
3. AI extracts relevant fields into a structured schema with source references.
4. Python normalizes values, calculates costs, and checks comparability.
5. UI displays a side-by-side comparison and, when requirements are supplied, supplier eligibility and recommendations.
6. AI summarizes important differences, risks, and unresolved issues.
7. User can ask a unified question; the investigation agent may use multiple tools to retrieve and verify evidence, explain prices, and investigate requirements or ranking blockers.
8. User reviews evidence, corrects extracted fields when necessary, and makes the final decision. Corrections invalidate stale results and trigger recalculation.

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
- Editable extracted fields with correction history and recalculation
- Structured procurement requirements and deterministic requirements matching
- Evidence-backed recommendation or explicit no-recommendation/needs-review outcome
- Evaluation on representative examples

### Week 3 Technical Extension (P1)
- Bounded single-agent investigation using existing comparison and evidence tools
- Small paired benchmark comparing direct LLM, structured workflow, and workflow with agentic investigation

### Nice to Have
- User-defined comparison weights
- Downloadable comparison report
- Natural-language or PDF RFQ extraction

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

Keep UI, extraction, normalization, comparison, requirements matching, agent orchestration, and evaluation logic separate. Reuse existing modules and Gemini function calling before introducing any new agent framework.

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

### Week 3 — Decision Intelligence, Agentic Investigation, Evaluation and Demo Day

**Priority:** P0 = core decision MVP and demo; P1 = bounded technical extensions targeted for Week 3, with unfinished work explicitly deferred to the winter portfolio upgrade.

#### Completed — Quotation Review Foundation

- [x] Improve UI readability and visual hierarchy.
- [x] Add an example scenario accessible in one click.
- [x] Let buyers ask for the evidence behind a quoted value and return the source document, page, and relevant excerpt when available.
- [x] Explain how totals are calculated or why price ranking is unavailable, using the existing calculations and comparison rules.
- [x] Fix the reported browser issues with file selection, two-quote analysis, ranking, and question submission.
- [x] Show concise answers to quotation questions and make supporting PDF excerpts and cost details expandable.
- [x] Measure extraction accuracy against manually labeled fields (initial recorded live evaluation; see Week 2 verification).
- [x] Test a clean installation.

#### 3.1 — Procurement Requirements (P0)

- [x] Define a Pydantic `ProcurementRequirements` schema with required products and quantities, currency, optional maximum budget, maximum delivery time, and minimum warranty.
- [x] Add a structured Streamlit requirements form; distinguish unspecified requirements from zero-valued constraints.
- [x] Validate inputs and normalize only supported units (e.g., warranty months/years); do not silently equate business days with calendar days.
- [x] Preserve the existing quote-only comparison when no requirements are supplied.

**Deliverable:** A validated, editable procurement requirement record shared by the comparison engine and agent. PDF RFQ parsing is not required.

**Implementation.** The form saves one validated record per Streamlit session, available to the decision engine and agent in later milestones. Quantities and budget use `Decimal`, blank limits use `None`, and explicit zeroes are preserved. Warranty is stored in months, and delivery retains its business-day or calendar-day unit. Currency validation checks the format of the three-letter code. The demo uses USD.

**Verification.** The targeted run passed 24 tests and the full suite passed 127 tests. AppTest used the existing sample PDFs with mocked Gemini responses. It saved 20 monitors, 20 stands, a USD 4,100 budget, seven business days, and a two-year warranty normalized to 24 months. Quote totals stayed at USD 3,980, USD 4,060, and USD 4,000, with BluePeak ranked first on price. Coverage included invalid drafts, explicit zeroes, clearing requirements, quotation corrections, and changes to the selected PDFs.

#### 3.2 — Decision Engine (P0)

- [x] Implement deterministic checks for product/quantity coverage, budget, delivery, warranty, currency, and price comparability using the current corrected quotation data.
- [x] Return per-requirement `PASS`, `FAIL`, or `UNKNOWN`, with reasons and available source references. Missing evidence must never imply compliance.
- [x] Keep price rank separate from requirements eligibility. Recommend the lowest-cost fully compliant offer only when the relevant offers are comparable and unresolved information cannot overturn the recommendation; handle ties, no eligible offers, and needs-review outcomes explicitly.
- [x] Display a requirements-match matrix, recommendation rationale, evidence, and unresolved issues. Preserve human approval as the final decision.
- [x] Recalculate eligibility and recommendations when requirements or extracted values change; invalidate stale summaries and answers as appropriate.
- [x] Add tests for cheapest-offer rejection, missing fields, no eligible supplier, ties, incompatible units/currency, and human corrections.

**Deliverable:** A requirements-aware recommendation that can differ from the existing price rank, with deterministic and auditable decision logic.

**Implementation.** Required quantities are minimums. The engine compares full order totals, including shipping, tax, and other charges, and flags additional units of requested products. Offers that include products outside the request go to buyer review. The engine evaluates verified PDF excerpts and saved buyer corrections, with their sources labeled in the matrix details. Unrecognized terms and pricing conflicts remain open for review. Quote corrections invalidate the existing quotation summary and answers. Saved requirement changes update the decision directly.

**Verification.** The focused run passed 99 tests, and the full suite passed 152 tests. Streamlit AppTest used the sample PDFs with mocked Gemini. Cedar was recommended at USD 4,060 while BluePeak retained the lowest price at USD 3,980. A second AppTest recommended a 24-monitor order at USD 960 over a 20-monitor order at USD 1,000 and flagged the four extra monitors. The tests also covered saved corrections, invalid drafts, clearing requirements, and explicit review and tie outcomes.

**Limitation.** The existing excerpt verifier supports labeled quotation text. Fields in complex PDF layouts may require buyer review even when extraction supplies a value and page. The decision uses the reviewed product lines and checks explicit delivery units and warranty periods. The 3.3 investigation tools can reuse the decision result and its source references.

#### 3.3 — Unified Investigative Agent (P1)

- [x] Inspect existing Gemini function declarations and reuse evidence lookup, price explanations, comparison results, and ranking-blocker functions.
- [x] Expose a minimal shared tool set for quotation field lookup, evidence retrieval/search, deterministic price facts, and requirements checks. Add general page-text search only if existing evidence lookup cannot support multi-step investigation.
- [x] Implement a bounded agent loop that selects tools dynamically, observes results, maintains investigation state, and decides whether to continue or finish.
- [x] Add a unified question entry point that can answer compound questions spanning price, requirements, and evidence without requiring manual mode selection; retain existing modes as a fallback.
- [x] Constrain investigation to the current quotations, validated requirements, and read-only tools. Validate tool arguments, cap steps/tool calls, handle timeouts and errors, and log the action/result trace.
- [x] Require supporting evidence for factual claims; report contradictions or missing information explicitly and abstain when unresolved. Do not silently overwrite extracted fields or override deterministic eligibility and cost logic.
- [x] Test dynamic multi-step tool selection, unsupported queries, conflicting/missing evidence, budget exhaustion, and tool failures using mocked responses; record a small live demonstration.
- [x] Show the initial procurement decision before the buyer starts an investigation. Search delivery clauses that could change the recommendation and report an explicit investigation outcome before showing the revised decision.
- [x] Simulate only verified, applicable whole-order delivery terms. Preserve saved quotation values and invalidate investigation results when quotations, requirements, or buyer corrections change.

**Deliverable:** A single-agent, tool-using investigation loop layered on the existing deterministic workflow, with observable traces and bounded execution. No multi-agent framework or external web search is required.

**Implementation.** Initial Procurement Decision uses the deterministic engine. Run Investigation starts Agentic Investigation for offers that could change the recommendation through expedited delivery. The workflow reports No new material evidence, New evidence found, Conflict unresolved, or Investigation failed. Revised Procurement Decision applies verified corrections to temporary quotations and evaluates them with the same engine. Failed runs can be retried with the same inputs. Each run allows eight model requests and twelve tool attempts, with a 100-second request timeout and automatic HTTP retries disabled. The unified question form and focused lookups remain available independently.

**Verification.** The full regression suite passed 193 tests. Streamlit AppTest verified that the initial Cedar recommendation at USD 4,060 rendered before any investigation call. On request, the agent verified a five-business-day whole-order clause and the simulation selected BluePeak at USD 3,980, a difference of USD 80. The stored quotation still showed 10 business days. Tests covered all four outcomes, cross-page conflicts, retry with the same inputs, reuse on reruns, and clearing stale results after changes to requirements, quotations, or saved corrections.

**Demonstration status.** The delivery-correction demonstration uses mocked Gemini tool selections and synthetic PDF text. A new live Vertex run for the full correction sequence has not been performed.

**Live demonstration.** Vertex AI `gemini-3.8-flash` investigated the three sample PDFs using verified extraction fixtures after live extraction encountered an HTTP 504. The saved requirements were 20 monitors, 20 stands, a USD 4,100 budget, delivery within seven business days, and a 24-month warranty. The agent recovered from an invalid price-tool argument, found BluePeak's USD 3,980 lowest calculated total, and used the returned quotation ID to check eligibility and verify the 10-business-day delivery on `bluepeak.pdf`, page 1. It reported Cedar as the compliant recommendation at USD 4,060. The investigation took 19.41 seconds in this run.

**Limitations.** Other live attempts encountered Vertex AI timeouts. Running live extraction and investigation in the same session remains unverified. Delivery simulation requires a single supported line of PDF text that states the whole-order scope, duration, and fee together. The verifier checks all pages for competing expedited terms or fee qualifiers. Wrapped clauses, complex layouts, and ambiguous terms may require buyer review.

#### 3.4 — Synthetic Benchmark and Comparative Evaluation (P1)

- [x] Define a common case format and output schema: requirements, 2–3 quotation PDFs, expected fields, costs, eligibility, recommendation or abstention, and supporting evidence.
- [x] Extend the existing labeled corpus and sample generator into 5–10 development cases and a separate held-out pilot of 10–20 cases. Include normal quotations, layout changes, missing/conflicting terms, pricing exceptions, and requirements violations. Keep the scope to one category, one currency, and text-based PDFs.
- [x] Generate structured facts and reference labels before rendering PDF templates; adjust expected answers to the visible evidence after injecting missing or conflicting information. Independently spot-check reference calculations and labels; do not expose ground truth to any evaluated system.
- [x] Implement three comparable methods: A — Direct LLM (no deterministic comparison tools); B — Structured Workflow (fixed extraction, calculation, validation and reasonable predefined recovery); C — the same workflow plus bounded agentic investigation.
- [x] Run all three methods on the same held-out cases using the same base model, source text, requirements, and output definitions. Record model settings and tool/step budgets.
- [x] Measure field accuracy, calculation accuracy, requirements eligibility, recommendation accuracy, correct abstention, evidence/citation correctness, unsupported claims, latency and API/token usage where available. Record failed runs and investigate errors by scenario.
- [x] Save case manifests, raw outputs, evaluation results, execution traces and reproduction instructions. Report actual paired results, sample-size limitations and synthetic-data limitations, including if C does not improve on B.

**Deliverable:** A reproducible small benchmark comparing the three architectures. A 100-case held-out benchmark and repeated runs are winter targets, not course MVP requirements.

**Implementation.** The benchmark generates five development and ten held-out cases with separate reference labels. B and C share the same extraction and fixed field recovery. C runs the existing delivery investigation only when the initial decision identifies a relevant candidate. The recorded B/C difference measures enabling the full delivery investigation feature.

**Verification.** The focused evaluation run passed 32 tests and the full suite passed 202 tests. Recreating the corpus yielded 35 identical files, including 31 PDFs. Vertex AI `gemini-3.8-flash` completed all 30 held-out method runs. A, B, and C returned 9/10, 7/10, and 9/10 correct decisions, respectively. C improved two decisions over B, covering a verified expedited clause and a delivery conflict, and regressed on zero. Median case latency was 29.29, 11.88, and 14.74 seconds. All 30 outputs received an evidence review. [Reproduction guide and results](evaluation/README.md#recorded-pilot-results)

**Limitations.** The pilot covers one synthetic category and one currency with one run per case. The direct model recommended a quote with missing freight. The structured workflows correctly requested review of the missing freight but abstained on a readable table layout their evidence verifier could not confirm. Use the paired results and these scenario limitations in the final demo.

#### Final Integration and Demo (P0)

- [ ] Compare assisted and manual review time on a small test if feasible; otherwise report it as not measured.
- [ ] Fix critical failure cases and rerun regression tests for quote-only and requirements-aware flows.
- [ ] Update README, architecture, actual evaluation results, setup, and known limitations.
- [ ] Prepare NABC and a two-minute demo: show price ranking, add requirements, reveal a changed recommendation, inspect evidence, and demonstrate an investigation trace if P1 is ready.
- [ ] Record which P0/P1 functions are implemented and tested, and which remain unverified or deferred.

**Milestone:** A repeatable evidence-backed procurement decision workflow with measurable results. P0 is the course delivery target; P1 adds an evaluated agentic investigation capability if completed and verified.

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
- Structured requirements can be entered and validated without changing the quote-only workflow.
- At least one test demonstrates that the recommended offer differs from the lowest-price offer because of procurement constraints.
- Eligibility, unknown requirements, incomparable offers, ties, and no-recommendation cases are handled explicitly, with evidence where available.

P1 extension acceptance criteria (separate from core MVP completion):

- A recorded case demonstrates a dynamically selected follow-up tool call based on a previous tool result; tool failure and step limits are handled safely.
- A held-out pilot compares A/B/C on identical tasks and reports measured accuracy, evidence quality, latency and cost/token usage where available, including failures and limitations.

Do not invent accuracy or time-saving figures. Report actual measurements.

## 7. Demo Storyboard

1. Introduce a buyer comparing three suppliers and show the original quotation PDFs.
2. Upload all three documents and reveal the normalized comparison and price ranking.
3. Enter a budget, maximum delivery time, and minimum warranty.
4. Show how requirements change supplier eligibility and the recommended offer, or lead to a needs-review outcome.
5. Open supporting evidence and show why a cheaper offer is unsuitable.
6. If the agent extension is ready, ask a compound question and show its tool trace and evidence-backed answer.
7. Show actual evaluation results and disclose unimplemented or unverified features.

## 8. Business Value Measurement

Measure:
- Time to compare three quotations
- Field extraction accuracy
- Unsupported-claim count
- Number of missing terms correctly flagged
- Human corrections required
- Requirements eligibility and recommendation accuracy
- Correct abstention and citation accuracy
- Latency and API/token usage across the three architectures (when the pilot is completed)

A small pilot is acceptable if its sample size and limitations are disclosed.

## 9. Risks and Fallbacks

**Risk:** PDFs have complex layouts.  
**Fallback:** Begin with text-based quotations and explicitly exclude scanned PDFs.

**Risk:** AI invents missing terms.  
**Fallback:** Require nullable fields and source evidence.

**Risk:** Product scope expands.  
**Fallback:** Keep the first version limited to one procurement category, one currency, structured requirements, and a single bounded agent. Preserve the deterministic workflow if agent investigation is unfinished or unreliable.

**Risk:** Synthetic cases favor the implemented rules or leak answers.  
**Fallback:** Separate development and held-out cases, vary layouts and scenario combinations, independently check labels, and disclose the lack of real-world validation.

**Risk:** Agent calls increase cost, latency, or unsupported conclusions.  
**Fallback:** Use read-only tools, validated arguments, a fixed execution budget, evidence checks, and explicit abstention.

## 10. Winter Portfolio Upgrade

- Expand the Week 3 pilot into a 100-case held-out benchmark; add repeated runs, paired uncertainty estimates, and a small real-world validation set if suitable documents are available.
- Compare document extraction approaches.
- Extend field-level evidence verification to broader document layouts and more complex commercial terms.
- Introduce asynchronous processing and persistent jobs.
- Expand regression tests, tracing, latency and cost analysis; complete any deferred Week 3 P1 tasks.
- Evaluate robustness on unseen document layouts.
- Document architecture and trade-offs.

**Current rule:** Winter-scale features are not part of the course MVP. Report the actual status of all Week 3 P0/P1 tasks; do not present planned or deferred work as completed.
