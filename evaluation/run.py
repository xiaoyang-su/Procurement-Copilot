"""Compare Gemini extraction with the PDF labels and queue summaries for human review."""

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from procurement_copilot.comparison import (
    NUMERIC_FIELDS, calculated_total, comparison_scope_matches, number, price_warnings, ranking, summary_rows,
)
from procurement_copilot.llm import quote_with_valid_pages, request_quote, summarize
from procurement_copilot.models import Quotation
from procurement_copilot.pdf_parser import extract_pdf_text

DIRECTORY = Path(__file__).resolve().parent
RUN_ERRORS = (errors.APIError, httpx.RequestError, ValueError)
EXTRACTION_RUN_ERRORS = (*RUN_ERRORS, OSError)


def load_answers():
    return json.loads((DIRECTORY / "answers.json").read_text(encoding="utf-8"))


def reference_quote(document):
    def fields(record):
        return {key: dict(zip(("value", "page"), pair or (None, None))) for key, pair in record.items()}

    return Quotation.model_validate({
        **fields(document["fields"]),
        "line_items": [fields(item) for item in document["line_items"]],
    })


def normalized(value):
    return " ".join((value or "").casefold().split()) or None


def score_extraction(expected, actual, page_numbers):
    issues = []
    fields_checked = 0

    def compare_fields(expected_record, actual_record, prefix=""):
        nonlocal fields_checked
        for key, reference in expected_record:
            if key == "line_items":
                continue
            fields_checked += 1
            path = prefix + key
            measured = getattr(actual_record, key)
            left, right = normalized(reference.value), normalized(measured.value)
            if left is not None and right is None:
                issue = "missing_value"
            elif left is None and right is not None:
                issue = "unsupported_value"
            elif key in NUMERIC_FIELDS and right is not None and number(measured.value) is None:
                issue = "invalid_number"
            elif left != right and (key not in NUMERIC_FIELDS or number(left) != number(right)):
                issue = "wrong_value"
            else:
                issue = None
            if issue:
                issues.append({"issue": issue, "field": path, "expected": reference.value, "actual": measured.value})
            if reference.page != measured.page or (measured.page is not None and measured.page not in page_numbers):
                issues.append({"issue": "wrong_page", "field": path,
                               "expected": reference.page, "actual": measured.page})

    compare_fields(expected, actual)
    remaining = list(enumerate(actual.line_items, 1))
    for index, reference in enumerate(expected.line_items, 1):
        name = normalized(reference.description.value)
        match = next((entry for entry in remaining if normalized(entry[1].description.value) == name), None)
        if match is None:
            issues.append({"issue": "missing_line", "field": f"line_items[{index}]",
                           "expected": reference.model_dump(), "actual": None})
        else:
            remaining.remove(match)
            compare_fields(reference, match[1], f"line_items[{index}].")
    for index, extra in remaining:
        issues.append({"issue": "extra_line", "field": f"response.line_items[{index}]",
                       "expected": None, "actual": extra.model_dump()})
    return fields_checked, issues


def run_error(exc, stage):
    if isinstance(exc, errors.APIError):
        return {"stage": stage, "type": type(exc).__name__, "api_status": exc.code}
    if isinstance(exc, ValidationError):
        return {"stage": stage, "type": "InvalidResponse",
                "schema_errors": exc.errors(include_input=False, include_context=False, include_url=False)}
    return {"stage": stage, "type": type(exc).__name__}


def review_queue(summary):
    return [
        {"statement": statement, "suppliers": [], "evidence": [], "status": "pending", "notes": ""}
        for statement in re.split(r"(?<=[.!?])\s+|\n+", summary.strip()) if statement
    ]


def totals(report):
    documents = list(report["documents"].values())
    groups = list(report["groups"].values())
    reviews = [review for group in groups for review in group.get("summary_review", [])]
    return {
        "pdfs_in_dataset": report["dataset_pdf_count"],
        "pdfs_attempted": len(documents),
        "pdfs_extracted": sum("extracted" in doc for doc in documents),
        "fields_checked": sum(doc.get("fields_checked", 0) for doc in documents),
        "page_references_checked": sum(doc.get("page_references_checked", 0) for doc in documents),
        "confirmed_extraction_errors": sum(len(doc.get("issues", [])) for doc in documents),
        "pdfs_pending_extraction": report["dataset_pdf_count"] - sum("extracted" in doc for doc in documents),
        "group_ranking_checks": sum("ranking" in group for group in groups),
        "group_ranking_mismatches": sum(
            "ranking" in group and group["ranking"] != group["expected_ranking"] for group in groups
        ),
        "summaries_generated": sum("summary" in group for group in groups),
        "groups_pending_summary_generation": report["dataset_group_count"] - sum("summary" in group for group in groups),
        "summary_statements_reviewed": sum(review["status"] != "pending" for review in reviews),
        "summary_statements_pending_review": sum(review["status"] == "pending" for review in reviews),
        "confirmed_unsupported_statements": sum(review["status"] == "unsupported" for review in reviews),
        "run_issues": len(report["run_issues"]),
    }


def write_report(output, report):
    report["counts"] = totals(report)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def generate_group_summary(client, report, name, named_quotes):
    result = report["groups"][name]
    try:
        result["summary"] = summarize(client, summary_rows(named_quotes), result["ranking"] is not None)
        result["summary_review"] = review_queue(result["summary"])
        result["summary_status"] = "generated"
    except RUN_ERRORS as exc:
        report["run_issues"].append({"group": name, **run_error(exc, "summary")})
        result["summary_status"] = "pending_retry"


def retry_summaries(client, output):
    report = json.loads(output.read_text(encoding="utf-8"))
    for name, result in report["groups"].items():
        if result["summary_status"] != "pending_retry":
            continue
        named_quotes = [
            (filename, quote_with_valid_pages(
                Quotation.model_validate(report["documents"][filename]["extracted"]),
                extract_pdf_text((DIRECTORY / "pdfs" / filename).read_bytes()),
            ))
            for filename in result["pdfs"]
        ]
        generate_group_summary(client, report, name, named_quotes)
        write_report(output, report)
        print(f"{name}: {result['summary_status']}", flush=True)
    return report


def evaluate(client, answers, output, *, source):
    report = {
        "source": source,
        "model": os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_pdf_count": len(answers["documents"]),
        "dataset_group_count": len(answers["groups"]),
        "counts": {},
        "run_issues": [],
        "documents": {},
        "groups": {},
    }
    usable = {}
    for filename, reference in answers["documents"].items():
        result = report["documents"][filename] = {}
        stage = "pdf"
        try:
            pages = extract_pdf_text((DIRECTORY / "pdfs" / filename).read_bytes())
            stage = "extraction"
            actual = request_quote(client, pages)
        except EXTRACTION_RUN_ERRORS as exc:
            report["run_issues"].append({"document": filename, **run_error(exc, stage)})
            result["status"] = "pending"
        else:
            fields_checked, issues = score_extraction(
                reference_quote(reference), actual, {page.page_number for page in pages},
            )
            usable[filename] = quote = quote_with_valid_pages(actual, pages)
            total = calculated_total(quote)
            result.update(status="scored", fields_checked=fields_checked, page_references_checked=fields_checked,
                          issues=issues, extracted=actual.model_dump(), calculated_total=str(total) if total is not None else None,
                          price_warnings=price_warnings(quote, total))
        write_report(output, report)
        print(f"{filename}: {result['status']}", flush=True)

    for name, group in answers["groups"].items():
        result = report["groups"][name] = dict(group)
        missing = [filename for filename in group["pdfs"] if filename not in usable]
        if missing:
            result["summary_status"] = "pending_extractions"
            result["missing_extractions"] = missing
        else:
            named_quotes = [(filename, usable[filename]) for filename in group["pdfs"]]
            quotes = [quote for _, quote in named_quotes]
            order = ranking(quotes, group["buyer_confirmed"])
            result["extracted_scope_matches"] = comparison_scope_matches(quotes, group["buyer_confirmed"])
            result["ranking"] = [[group["pdfs"][i] for i in tie] for tie in order] if order is not None else None
            generate_group_summary(client, report, name, named_quotes)
        write_report(output, report)
        print(f"{name}: {result['summary_status']}", flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Path for the JSON report")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--recount", action="store_true", help="Update counts after editing the human review in the JSON")
    mode.add_argument("--retry-summaries", action="store_true", help="Retry only failed summaries using saved extractions")
    args = parser.parse_args()
    if args.recount:
        report = json.loads(args.output.read_text(encoding="utf-8"))
        write_report(args.output, report)
    else:
        if not args.retry_summaries and args.output.exists():
            parser.error("Choose a new output file to preserve earlier results and manual reviews.")
        if args.retry_summaries and not args.output.is_file():
            parser.error("Choose an existing report to retry failed summaries.")
        load_dotenv(DIRECTORY.parent / ".env")
        key = os.getenv("GOOGLE_API_KEY")
        if not key:
            parser.error("GOOGLE_API_KEY is required for a live evaluation.")
        with genai.Client(vertexai=True, api_key=key, http_options=types.HttpOptions(
            timeout=45000, retry_options=types.HttpRetryOptions(attempts=1),
        )) as client:
            if args.retry_summaries:
                saved_model = json.loads(args.output.read_text(encoding="utf-8"))["model"]
                os.environ["GEMINI_MODEL"] = saved_model
                report = retry_summaries(client, args.output)
            else:
                report = evaluate(
                    client, load_answers(), args.output,
                    source="Live Gemini on Vertex AI Express Mode, synthetic quotation PDF text",
                )
    print(json.dumps(report["counts"], indent=2))


if __name__ == "__main__":
    main()
