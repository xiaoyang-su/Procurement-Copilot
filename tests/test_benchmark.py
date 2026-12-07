import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from google.genai import types

from evaluation.benchmark import run
from evaluation.benchmark_cases import HELD_OUT, RUSH, generate, load_cases, load_pages, read_json
from evaluation.benchmark_methods import fixed_recovery, run_case, workflow_output
from evaluation.benchmark_schema import CaseOutput, check_keys
from evaluation.benchmark_scoring import grounded, score, score_output
from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.decision import evaluate_decision
from procurement_copilot.investigation import DELIVERY_SEARCH_QUERY
from procurement_copilot.models import ExtractedField, Quotation
from procurement_copilot.pdf_parser import PageText


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("benchmark") / "corpus"
    generate(root)
    return root


def case_data(corpus, number, split="held-out"):
    root = corpus / split
    case = load_cases(root)[number - 1]
    pages = load_pages(root, case)
    reference = read_json(root / "references.json")[case.case_id]
    quotes = {file: Quotation.model_validate(record["quotation"]) for file, record in reference["offers"].items()}
    return case, pages, reference, quotes


def mock_workflow(case, pages, quotes, *, direct_failure=False, failed_extraction=None, failed_investigation=False):
    items = [(name, pages[name], ReviewedQuote(quotes[name])) for name in case.files]
    baseline = evaluate_decision(case.requirements, items)
    direct_output = workflow_output(items, case.requirements, baseline)
    pdf_suppliers = {quote.supplier.value: quote for quote in quotes.values()}
    seen = []

    def candidate(part):
        return types.GenerateContentResponse(candidates=[
            types.Candidate(content=types.Content(role="model", parts=[part]), finish_reason="STOP"),
        ], usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=2, total_token_count=3))

    def call(name, args):
        return candidate(types.Part(function_call=types.FunctionCall(name=name, args=args)))

    def generate_content(*, model, contents, config):
        assert model == "test-model"
        seen.append(contents)
        if config.response_schema is CaseOutput:
            assert set(json.loads(contents)) == {"requirements", "check_keys", "quotations"}
            assert config.tools is None
            return candidate(types.Part(text="malformed JSON" if direct_failure else direct_output.model_dump_json()))
        if config.response_schema is Quotation:
            for supplier, quote in pdf_suppliers.items():
                if supplier in contents:
                    if supplier == failed_extraction:
                        raise httpx.ReadTimeout("deliberate")
                    return candidate(types.Part(text=quote.model_dump_json()))
            pytest.fail("The extraction did not receive a known source quotation.")
        if failed_investigation:
            raise httpx.ReadTimeout("deliberate")
        if len(contents) == 1:
            request = json.loads(contents[0].parts[0].text)
            assert set(request) == {"question", "current_quotations", "requirements_saved", "target_quote_ids"}
            return call("search_document", {"quote_id": request["target_quote_ids"][0], "query": DELIVERY_SEARCH_QUERY})
        result = contents[-1].parts[0].function_response.response
        if "hits" in result:
            return call("reextract_field", {"quote_id": result["quote_id"], "field": "delivery",
                                            "hit_ids": [hit["hit_id"] for hit in result["hits"]]})
        return candidate(types.Part(text=json.dumps({"outcome": "answered", "result_ids": [result["result_id"]]})))

    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)), seen


def test_corpus_facts_are_visible_and_splits_are_disjoint(corpus):
    all_suppliers = set()
    for split, count in (("development", 5), ("held-out", 10)):
        root = corpus / split
        manifest = read_json(root / "manifest.json")
        assert len(manifest) == count
        assert {tuple(record) for record in manifest} == {("case_id", "files", "requirements")}
        for index in range(1, count + 1):
            case, pages, reference, quotes = case_data(corpus, index, split)
            assert case.requirements.currency == "USD"
            assert all(grounded(pages, citation) for citation in reference["evidence"])
            for filename, quote in quotes.items():
                assert quote.supplier.value not in all_suppliers
                all_suppliers.add(quote.supplier.value)
                for record in (quote, *quote.line_items):
                    for name, field in record:
                        if name == "line_items":
                            continue
                        if field.value is None:
                            assert field.page is None
                            continue
                        assert grounded(pages, {"filename": filename, "page": field.page, "excerpt": field.value})


def test_reference_arithmetic_and_eligibility_spot_check(corpus):
    _, _, reference, _ = case_data(corpus, 1)
    assert Decimal(reference["offers"]["offer-1.pdf"]["calculated_total"]) == 10 * (147 + 20) + 15 + 31
    assert Decimal(reference["offers"]["offer-3.pdf"]["calculated_total"]) == 10 * (145 + 20) + 58
    assert reference["selected"] == ["offer-2.pdf"]
    _, _, reference, _ = case_data(corpus, 2)
    assert 10 * (153 + 18) == 10 * (149 + 20) + 20
    assert reference["status"] == "tie" and len(reference["selected"]) == 2
    _, _, reference, _ = case_data(corpus, 5)
    assert Decimal(reference["offers"]["offer-1.pdf"]["calculated_total"]) == 10 * (151 + 20) + 30
    assert reference["offers"]["offer-1.pdf"]["checks"]["price"] == "UNKNOWN"
    _, _, reference, _ = case_data(corpus, 8)
    assert reference["offers"]["offer-1.pdf"]["checks"]["delivery"] == "FAIL"


def test_fixed_recovery_preserves_missing_charges_and_abstains_on_conflicts(corpus):
    _, pages, _, quotes = case_data(corpus, 4)
    quote = quotes["offer-1.pdf"]
    quote.tax = ExtractedField(value=None, page=None)
    quote.warranty.page = 99
    original_pages = pages["offer-1.pdf"]
    recovered, changes = fixed_recovery(quote, [*original_pages, PageText(2, "Delivery: 12 business days")])
    assert recovered.shipping.value is None
    assert recovered.tax == ExtractedField(value="0.00", page=1)
    assert recovered.warranty.page == 1
    assert recovered.delivery == ExtractedField(value=None, page=None)
    assert quote.warranty.page == 99
    assert {change["field"] for change in changes} == {"tax", "warranty", "delivery"}


@pytest.mark.parametrize(("number", "outcome", "status", "selected"), [
    (7, "new_evidence", "recommended", ["offer-1.pdf"]),
    (8, "no_new_evidence", "recommended", ["offer-2.pdf"]),
    (9, "conflict", "needs_review", []),
])
def test_methods_share_extractions_and_preserve_raw_delivery(corpus, number, outcome, status, selected, monkeypatch):
    case, pages, reference, quotes = case_data(corpus, number)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    client, seen = mock_workflow(case, pages, quotes)
    result = run_case(client, case, pages, "test-model")
    assert [call["stage"] for call in result["calls"]] == [
        "direct", "extraction:offer-1.pdf", "extraction:offer-2.pdf", *["investigation"] * 3,
    ]
    assert HELD_OUT[number - 1].name not in str(seen)
    baseline = result["methods"]["B"]["output"]
    investigation = result["methods"]["C"]
    assert baseline["selected"] == ["offer-2.pdf"]
    assert investigation["output"]["offers"][0]["quotation"] == baseline["offers"][0]["quotation"]
    assert investigation["investigation"] == outcome
    assert investigation["output"]["status"] == status
    assert investigation["output"]["selected"] == selected
    assert [step["tool"] for step in investigation["trace"]] == ["search_document", "reextract_field"]
    scored = score_output(investigation["output"], reference, pages, check_keys(case.requirements),
                          {"status": "pending", "unsupported_claims": []})
    assert scored["metrics"]["decisive_evidence_coverage.correct"] == len(reference["evidence"])


def test_operational_errors_and_no_investigation_are_distinct(corpus, monkeypatch):
    case, pages, _, quotes = case_data(corpus, 7)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    client, _ = mock_workflow(case, pages, quotes, direct_failure=True, failed_investigation=True)
    result = run_case(client, case, pages, "test-model")
    assert result["methods"]["A"]["error"]["type"] == "InvalidResponse"
    assert result["methods"]["B"]["status"] == "completed"
    failed = result["methods"]["C"]
    assert failed["status"] == "failed" and failed["error"]["type"] == "timeout"
    assert failed["initial_output"]["selected"] == ["offer-2.pdf"]
    client, _ = mock_workflow(case, pages, quotes, failed_extraction=quotes["offer-1.pdf"].supplier.value)
    result = run_case(client, case, pages, "test-model")
    assert result["methods"]["A"]["status"] == "completed"
    assert result["shared"]["failures"]["offer-1.pdf"]["type"] == "ReadTimeout"
    assert result["methods"]["C"]["error"]["stage"] == "shared_extraction"


def test_end_to_end_run_and_score_files_remain_separate(corpus, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    split = corpus / "development"
    mock_clients = {}
    for index in range(1, 6):
        case, pages, _, quotes = case_data(corpus, index, "development")
        mock_clients[case.case_id] = mock_workflow(case, pages, quotes)[0]
    monkeypatch.setattr("evaluation.benchmark.run_case",
                        lambda _, case, pages, model: run_case(mock_clients[case.case_id], case, pages, model))
    raw = tmp_path / "raw.json"
    run(None, split, raw, "test-model", workers=2)
    report = score(split, raw, tmp_path / "score.json")
    assert report["all_methods_completed"] == 5
    assert report["paired"]["B/C"]["improved"] == ["dev-04", "dev-05"]
    assert report["investigation_outcomes"] == {"not_triggered": 3, "new_evidence": 1, "conflict": 1}
    assert report["actual_api_usage"]["requests"] == 21
    assert report["actual_api_usage"]["total_token_count"]["tokens"] == 63
    assert "references" not in read_json(raw)
    assert report["methods"]["C"]["logical_usage"]["requests"] == 16
    assert report["methods"]["C"]["pending_outputs"] == 5
    run(None, split, raw, "test-model", workers=2, resume=True)
    assert len(read_json(raw)["cases"]) == 5


def test_missing_lines_stay_in_denominator_and_fake_citations_are_invalid(corpus, monkeypatch):
    case, pages, reference, quotes = case_data(corpus, 7)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    client, _ = mock_workflow(case, pages, quotes)
    output = run_case(client, case, pages, "test-model")["methods"]["C"]["output"]
    output["offers"][0]["quotation"]["line_items"].pop()
    output["evidence"].append({"filename": "offer-1.pdf", "page": 1, "excerpt": RUSH})
    result = score_output(output, reference, pages, check_keys(case.requirements),
                          {"status": "pending", "unsupported_claims": []})
    assert result["metrics"]["field_accuracy.total"] == 32
    assert result["metrics"]["field_accuracy.correct"] == 29
    assert result["metrics"]["field_page_accuracy.correct"] == 29
    assert len(result["invalid_citations"]) == 1
