# Quotation evaluation

`pdfs/` contains ten fictional text-based quotations across eleven pages. The layouts include a price table, item cards, and a quote letter. The three app demo PDFs are under `data/samples/`.

- [answers.json](answers.json) records the PDF labels. Each field has a `[value, page]` pair or `null` for a value absent from the source. Product rows follow document order. The document entries include calculated totals and price warnings. The two- and three-quote groups record scope compatibility and expected ranking by PDF, with ties grouped together.
- [mock_responses.json](mock_responses.json) holds repeatable Gemini responses with malformed numbers, incorrect and out-of-range pages, and an invalid schema. The pytest tests also simulate complete responses, omissions, unexpected values, and request failures.
- [results.json](results.json) records the live Gemini evaluation, human summary checks, offline verification, and earlier connection failures for the original comparison rules.

## Run from the repository root

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evaluation.run --output evaluation/results-new.json
```

Pytest isolates the local `.env` and mocks Gemini calls. The second command loads the project's Vertex AI Express Mode configuration and sends the synthetic PDF text and derived comparison rows to Gemini. Choose a new output path for each run. Each document is extracted once and reused across the specified groups.

The runner checks quote fields and uniquely labeled product rows. It matches lines by case-insensitive description, ignoring whitespace and row order. An unmatched description produces a missing or extra line entry. The runner counts scalar field slots on the quote and on matched lines, including explicitly absent values. It checks page slots independently on the same fields, including expected nulls. Numeric formats that represent the same decimal value are equivalent. Text comparisons ignore case and repeated whitespace. Equivalent rewordings may need manual review. API and malformed-response failures appear in `run_issues`.

## Review summaries

For each statement in a group's `summary_review`, compare every factual clause with the PDFs and the expected ranking. Check quoted versus calculated amounts, currency, invented terms, and any ranking when comparison is disabled. Keep the original statement and enter the suppliers, PDF names and pages, status, and a brief note. Use `supported` for verified facts or clearly stated assumptions or recommendations, `unsupported` for a confirmed material claim that lacks evidence or contradicts it, and `pending` when evidence still needs review.

```powershell
.\.venv\Scripts\python.exe -m evaluation.run --output evaluation/results-new.json --retry-summaries
.\.venv\Scripts\python.exe -m evaluation.run --output evaluation/results-new.json --recount
```

The retry command reuses the saved extractions and keeps the earlier failure records. After editing the human reviews, `--recount` refreshes the counts without a Gemini call. To recreate the fictional PDF sources, run `.\.venv\Scripts\python.exe -m evaluation.generate_pdfs`.

## Week 3 paired procurement benchmark

The benchmark has five development cases and ten held-out cases. Each case has two or three fictional quotes for office monitors and stands in USD. The generator writes PDFs, a runner manifest with filenames and requirements, and a separate reference file for each split. Reference amounts and decisions come from hand-specified source facts and visible terms. The offline tests verify the rendered references and independently recalculate representative totals.

| Method | Workflow |
| --- | --- |
| A · Direct LLM | One Gemini request for the entire case. Gemini extracts, calculates, checks requirements, and cites evidence. |
| B · Structured Workflow | Gemini extracts each quote. Fixed recovery checks labeled fields and page references. Python computes totals and applies the deterministic decision rules. |
| C · Workflow + Investigation | Uses B's exact initial snapshot. When a cheaper or tied offer could qualify through expedited delivery, the existing Gemini investigation searches and verifies the terms and can simulate a revised decision. |

The runner uses the same parsed pages, requirements, and configured model for all three methods. The scorer opens the reference labels only after the run. The direct method has access to all pages in its prompt. The investigation accesses pages through source-scoped tools. The B/C comparison measures the effect of enabling delivery investigation, including the tools and the model's orchestration.

### Reproduce or rescore

Run from the repository root. The live commands use the Vertex AI key and model from the environment or local `.env`.

```powershell
.\.venv\Scripts\python.exe -m evaluation.benchmark generate --output output/benchmark-corpus
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evaluation.benchmark run --corpus output/benchmark-corpus --split development --workers 2 --output output/benchmark-dev.json
.\.venv\Scripts\python.exe -m evaluation.benchmark run --corpus output/benchmark-corpus --split held-out --workers 2 --output output/benchmark-pilot.json
.\.venv\Scripts\python.exe -m evaluation.benchmark score --corpus output/benchmark-corpus --split held-out --run output/benchmark-pilot.json --output output/benchmark-score.json
```

Use a fresh output path per run. An interrupted run can resume with the same command and `--resume`. It runs only unrecorded cases and checks the model settings, manifest, and source text fingerprints. The scorer also accepts compressed raw run files. Use `--reviews` with matching manual adjudications when rescoring a saved run. A new live run needs its own review.

The raw run records the manifest, completed outputs, failures, API responses, and C's tool trace. The score report includes per-case mismatches and exposes numerators and denominators. Accuracy denominators include every expected field of a missing product row. Extra rows are recorded separately. Decision accuracy requires the correct outcome and exact set of selected files. Correct abstention requires the expected `needs_review` or `no_eligible_offer` outcome.

Citation correctness checks that submitted excerpts appear on the claimed page. Decisive evidence coverage checks whether the decision cites the reference excerpts. The review record captures the separate assessment of key claims against the PDFs. Reported structured claim flags include contradictions with the reference rules. Where a statement repeats a flagged structured error, the review notes it without incrementing the separate unsupported-reason count.

Cases run with two workers in the recorded pilot. Latency is elapsed per case and includes API time. Logical B and C measurements each include the shared extraction. The run's actual usage totals count that extraction once. Missing token metadata is recorded as unavailable.

### Recorded pilot results

The December 6, 2026 pilot used Vertex AI Express Mode and `gemini-3.8-flash` with default generation and thinking settings. A used one request per case. B made one extraction request per quote. C allowed eight additional model requests and twelve tool attempts per triggered case. Each request had a 100-second timeout and one HTTP attempt.

All 15 development method runs completed after a [connection-failed development attempt](pilot/development-connection-failure.json.gz) was retried with network access. See the [development run](pilot/development-run.json.gz) and [development score](pilot/development-score.json).

All 30 held-out method runs completed. Each column covers the same ten cases and 21 quotes. The underlying records are in the [raw run and tool traces](pilot/held-out-run.json.gz), the [scored report](pilot/held-out-score.json), and the [evidence review](pilot/held-out-reviews.json).

| Metric | A · Direct LLM | B · Structured Workflow | C · Workflow + Investigation |
| --- | ---: | ---: | ---: |
| Correct fields | 336/336 | 336/336 | 336/336 |
| Correct field pages | 336/336 | 336/336 | 336/336 |
| Correct calculated totals | 20/21 | 21/21 | 21/21 |
| Correct offer eligibility | 20/21 | 19/21 | 20/21 |
| Correct requirement and price checks | 144/147 | 142/147 | 143/147 |
| Correct final decisions | 9/10 | 7/10 | 9/10 |
| Correct abstentions on expected abstentions | 4/5 | 4/5 | 5/5 |
| Submitted citations found on the cited page | 130/130 | 266/266 | 269/269 |
| Decisive evidence covered in the decision | 13/14 | 10/14 | 14/14 |
| Unsupported structured claims flagged | 5 | 3 | 0 |
| Additional unsupported reason claims after review | 0 | 0 | 0 |
| Median case latency | 29.29 s | 11.88 s | 14.74 s |
| Logical model requests | 10 | 21 | 30 |
| Logical reported tokens | 90,944 | 53,004 | 77,266 |

The pilot made 40 API requests and recorded 168,210 total tokens with shared extraction counted once. Token totals include thinking where the provider reported it. No monetary API cost was measured. All 30 outputs received a case-level evidence review.

- C investigated three cases. It verified a five-business-day, whole-order option at no extra charge and shifted the simulated recommendation to an offer that was USD 55 cheaper (`pilot-07`). It also escalated conflicting rush terms for buyer review (`pilot-09`). In `pilot-08`, it verified that the quoted order fell below the expedited minimum and retained B's recommendation. C improved two decisions over B, regressed on zero, and left the other eight decisions unchanged.
- A recommended the quote with missing freight (`pilot-04`). B and C correctly requested review because the printed amount did not establish the complete cost. A also mixed price comparability with budget and warranty eligibility in one check in `pilot-03`, where all methods correctly declined to recommend either offer.
- A correctly recommended the cheaper table-layout quote (`pilot-06`). B and C extracted the fields but could not verify the item rows with the current labeled-text matcher, so both abstained. The initial result also left C without a delivery target.

The pilot uses a single synthetic category, one currency, ten held-out cases, and one run per case. It shows where the three workflows differed under these layouts, prompts, and tool rules. Production accuracy, run-to-run variability, and the effect of model orchestration alone require separate evidence. The recorded run also leaves complex layouts and conditional terms outside the current verifier's supported patterns for buyer review.

To reproduce the recorded scores from the archived responses:

```powershell
.\.venv\Scripts\python.exe -m evaluation.benchmark score --corpus output/benchmark-corpus --split held-out --run evaluation/pilot/held-out-run.json.gz --reviews evaluation/pilot/held-out-reviews.json --output output/recorded-pilot-score.json
```
