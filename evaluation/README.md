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
