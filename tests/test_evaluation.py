import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from evaluation.run import DIRECTORY, evaluate, load_answers, reference_quote, retry_summaries, score_extraction, totals
from procurement_copilot.comparison import calculated_total, comparison_scope_matches, price_warnings, ranking
from procurement_copilot.llm import extract_quote, request_quote
from procurement_copilot.pdf_parser import extract_pdf_text

ANSWERS = load_answers()


def mocked_client(generate_content):
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))


@pytest.fixture
def simulated_responses():
    return json.loads((DIRECTORY / "mock_responses.json").read_text(encoding="utf-8"))


def pdf_pages(filename):
    return extract_pdf_text((DIRECTORY / "pdfs" / filename).read_bytes())


@pytest.mark.parametrize(("filename", "label"), ANSWERS["documents"].items())
def test_pdf_labels_and_simulated_extraction(filename, label):
    pages = pdf_pages(filename)
    expected = reference_quote(label)
    assert len(pages) == label["page_count"]
    for record in (expected, *expected.line_items):
        for key, field in record:
            if key == "line_items":
                continue
            if field.value is None:
                assert field.page is None
            else:
                source = pages[field.page - 1].text
                assert field.value in source or field.value in source.replace(",", "")

    def generate_content(*, contents, **kwargs):
        assert expected.supplier.value in contents
        assert all(f"[PAGE {page.page_number}]\n{page.text}" in contents for page in pages)
        return SimpleNamespace(text=expected.model_dump_json())

    quote = extract_quote(mocked_client(generate_content), pages)
    assert quote == expected
    total = calculated_total(quote)
    assert total == (Decimal(label["calculated_total"]) if label["calculated_total"] is not None else None)
    assert price_warnings(quote, total) == [tuple(warning) for warning in label["price_warnings"]]


@pytest.mark.parametrize("group", ANSWERS["groups"].values(), ids=ANSWERS["groups"])
def test_labeled_comparison_group(group):
    quotes = [reference_quote(ANSWERS["documents"][filename]) for filename in group["pdfs"]]
    assert comparison_scope_matches(quotes, group["buyer_confirmed"]) == group["scope_matches"]
    order = ranking(quotes, group["buyer_confirmed"])
    actual = [[group["pdfs"][index] for index in tie] for tie in order] if order is not None else None
    assert actual == group["expected_ranking"]


def test_invalid_number_and_pages_are_counted_and_bad_reference_is_removed(simulated_responses):
    client = mocked_client(lambda **kwargs: SimpleNamespace(text=json.dumps(simulated_responses["invalid_fields"])))
    pages = pdf_pages("d-wren.pdf")
    expected = reference_quote(ANSWERS["documents"]["d-wren.pdf"])
    raw = request_quote(client, pages)
    assert raw.warranty.page == 99
    count, issues = score_extraction(expected, raw, {1, 2})
    assert count == 13
    assert {(item["issue"], item["field"]) for item in issues} == {
        ("invalid_number", "shipping"), ("invalid_number", "line_items[1].quantity"),
        ("wrong_page", "delivery"), ("wrong_page", "warranty"),
    }
    displayed = extract_quote(client, pages)
    assert displayed.warranty.page is None
    assert displayed.delivery.page == 1
    assert calculated_total(displayed) is None


def test_invalid_model_schema_is_reproducible(simulated_responses):
    client = mocked_client(lambda **kwargs: SimpleNamespace(text=json.dumps(simulated_responses["invalid_schema"])))
    with pytest.raises(ValidationError):
        extract_quote(client, pdf_pages("a-pine.pdf"))


def test_scorer_logs_missing_wrong_unsupported_and_extra_values():
    expected = reference_quote(ANSWERS["documents"]["e-lark.pdf"])
    actual = expected.model_copy(deep=True)
    actual.shipping.value = "0"
    actual.payment_terms.value = None
    actual.quoted_total.value = "196"
    actual.line_items[0].description.value = "Wrong headset"
    count, issues = score_extraction(expected, actual, {1})
    assert count == 10
    assert {(issue["issue"], issue["field"]) for issue in issues} == {
        ("unsupported_value", "shipping"), ("missing_value", "payment_terms"),
        ("wrong_value", "quoted_total"), ("missing_line", "line_items[1]"),
        ("extra_line", "response.line_items[1]"),
    }


def test_scorer_matches_out_of_order_products_by_description():
    expected = reference_quote(ANSWERS["documents"]["a-pine.pdf"])
    actual = expected.model_copy(deep=True)
    actual.line_items.reverse()
    actual.quoted_total.value = "1,600"
    assert score_extraction(expected, actual, {1}) == (16, [])


def test_report_keeps_operational_failures_and_pending_claims_separate(tmp_path, simulated_responses):
    def generate_content(*, contents, config, **kwargs):
        if config.response_schema is None:
            assert '"price_comparison_allowed": true' in contents
            return SimpleNamespace(text="Pine is lowest at USD 1,600.00. Pine provides free on-site installation.")
        if "Lark Audio Supply" in contents:
            return SimpleNamespace(text=json.dumps(simulated_responses["invalid_schema"]))
        if "Wren Audio Supply" in contents:
            raise httpx.ConnectError("Network unavailable")
        assert "Pricing schedule" in contents or "QUOTATION / ITEM OFFER" in contents
        for label in ANSWERS["documents"].values():
            if label["fields"]["supplier"][0] in contents:
                return SimpleNamespace(text=reference_quote(label).model_dump_json())
        pytest.fail("Unrecognized quotation")

    answers = {
        "documents": {filename: ANSWERS["documents"][filename]
                      for filename in ("a-pine.pdf", "b-marsh.pdf", "c-field.pdf", "d-wren.pdf", "e-lark.pdf")},
        "groups": {name: ANSWERS["groups"][name] for name in ("matching-multiline", "omitted-charges")},
    }
    output = tmp_path / "simulated-report.json"
    report = evaluate(mocked_client(generate_content), answers, output, source="Simulated Gemini responses")
    assert json.loads(output.read_text(encoding="utf-8"))["source"] == "Simulated Gemini responses"
    assert report["counts"]["fields_checked"] == 48
    assert report["counts"]["run_issues"] == 2
    assert report["counts"]["confirmed_extraction_errors"] == 0
    assert report["counts"]["summary_statements_pending_review"] == 2
    assert report["counts"]["confirmed_unsupported_statements"] == 0
    assert report["counts"]["groups_pending_summary_generation"] == 1
    assert [issue["type"] for issue in report["run_issues"]] == ["ConnectError", "InvalidResponse"]
    reviews = report["groups"]["matching-multiline"]["summary_review"]
    assert reviews[0]["statement"] == "Pine is lowest at USD 1,600.00."
    assert "installation" not in pdf_pages("a-pine.pdf")[0].text.casefold()
    reviews[0]["status"] = "supported"
    reviews[1]["status"] = "unsupported"
    assert totals(report)["confirmed_unsupported_statements"] == 1
    assert totals(report)["summary_statements_reviewed"] == 2


def test_retry_only_failed_summaries_and_keep_run_failure(tmp_path):
    group = ANSWERS["groups"]["matching-multiline"]
    answers = {
        "documents": {filename: ANSWERS["documents"][filename] for filename in group["pdfs"]},
        "groups": {"matching-multiline": group},
    }

    def extraction_only(*, contents, config, **kwargs):
        if config.response_schema is None:
            raise httpx.ReadTimeout("Mock summary timeout")
        for label in answers["documents"].values():
            if label["fields"]["supplier"][0] in contents:
                return SimpleNamespace(text=reference_quote(label).model_dump_json())
        pytest.fail("Unrecognized quotation")

    def recovered_summary(*, contents, config, **kwargs):
        assert config.response_schema is None
        assert '"price_comparison_allowed": true' in contents
        return SimpleNamespace(text="Pine is lowest at USD 1,600.00.")

    output = tmp_path / "retry-report.json"
    report = evaluate(mocked_client(extraction_only), answers, output, source="Simulated Gemini responses")
    assert report["groups"]["matching-multiline"]["summary_status"] == "pending_retry"
    report = retry_summaries(mocked_client(recovered_summary), output)
    assert report["counts"]["summaries_generated"] == 1
    assert report["counts"]["run_issues"] == 1
    assert report["counts"]["summary_statements_pending_review"] == 1
