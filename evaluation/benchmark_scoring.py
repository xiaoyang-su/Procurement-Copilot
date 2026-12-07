"""Score saved benchmark runs offline against the visible-source references."""

import json
from collections import Counter
from statistics import median

from evaluation.benchmark_cases import input_snapshot, load_cases, read_json, write_json
from evaluation.benchmark_methods import METHODS
from evaluation.benchmark_schema import CaseOutput, check_keys
from evaluation.run import score_extraction
from procurement_copilot.comparison import number
from procurement_copilot.evidence import normalized
from procurement_copilot.models import Quotation

USAGE_FIELDS = ("prompt_token_count", "candidates_token_count", "thoughts_token_count",
                "cached_content_token_count", "tool_use_prompt_token_count", "total_token_count")
SCORED_METRICS = ("field_accuracy", "field_page_accuracy", "calculation_accuracy", "eligibility_accuracy",
                  "check_accuracy", "recommendation_accuracy", "correct_abstention",
                  "citation_correctness", "decisive_evidence_coverage")


def metric(correct, total):
    return {"correct": int(correct), "total": total, "rate": correct / total if total else None}


def amount_matches(expected, actual):
    return actual is None if expected is None else actual is not None and number(expected) == number(actual)


def source_text(pages, citation):
    return next((normalized(page.text) for page in pages.get(citation["filename"], [])
                 if page.page_number == citation["page"]), "")


def grounded(pages, citation):
    excerpt = normalized(citation["excerpt"])
    return bool(excerpt and excerpt in source_text(pages, citation))


def usage(calls):
    metadata = [call.get("response", {}).get("usage_metadata", {}) for call in calls]
    counts = {}
    for field in USAGE_FIELDS:
        values = [record[field] for record in metadata if record.get(field) is not None]
        counts[field] = {"tokens": sum(values) if values else None, "requests_reported": len(values)}
    return {"requests": len(calls), "requests_with_usage": sum(bool(record) for record in metadata), **counts}


def latency(records):
    times = sorted(record["elapsed_ms"] for record in records
                   if record["status"] == "completed" and "elapsed_ms" in record)
    return {"completed_cases": len(times), "median_ms": median(times) if times else None,
            "min_ms": times[0] if times else None, "max_ms": times[-1] if times else None}


def field_slots(quotation):
    keys = {name for name, _ in quotation if name != "line_items"}
    line_keys = {f"line_items[{index}].{name}" for index, line in enumerate(quotation.line_items, 1) for name, _ in line}
    return keys | line_keys


def missing_slots(slots, issues, *, pages=False):
    wrong = set()
    for issue in issues:
        path = issue["field"]
        if issue["issue"] == "missing_line":
            wrong.update(slot for slot in slots if slot.startswith(path + "."))
        elif (issue["issue"] == "wrong_page") == pages and path in slots:
            wrong.add(path)
    return wrong


def adjudicate(reviews, case_id, method):
    review = reviews.get(case_id, {}).get(method)
    if review is None:
        return {"status": "pending", "unsupported_claims": []}
    if (review.get("status") != "reviewed" or not isinstance(review.get("unsupported_claims"), list)
            or any(not isinstance(claim, str) or not claim.strip() for claim in review["unsupported_claims"])
            or not review.get("notes")):
        raise ValueError(f"Invalid claim review for {case_id} method {method}.")
    return review


def score_output(record, reference, pages, expected_keys, review):
    output = CaseOutput.model_validate(record)
    offers = {offer.filename: offer for offer in output.offers}
    metrics = Counter()
    issues = {}
    unsupported_structured = []
    for filename, label in reference["offers"].items():
        offer = offers[filename]
        expected = Quotation.model_validate(label["quotation"])
        slots = field_slots(expected)
        _, field_issues = score_extraction(expected, offer.quotation, {page.page_number for page in pages[filename]})
        metrics["field_accuracy.correct"] += len(slots - missing_slots(slots, field_issues))
        metrics["field_accuracy.total"] += len(slots)
        metrics["field_page_accuracy.correct"] += len(slots - missing_slots(slots, field_issues, pages=True))
        metrics["field_page_accuracy.total"] += len(slots)
        metrics["extra_lines"] += sum(issue["issue"] == "extra_line" for issue in field_issues)
        metrics["calculation_accuracy.total"] += 1
        metrics["eligibility_accuracy.total"] += 1
        metrics["check_accuracy.total"] += len(expected_keys)
        calculated_correct = amount_matches(label["calculated_total"], offer.calculated_total)
        metrics["calculation_accuracy.correct"] += calculated_correct
        metrics["eligibility_accuracy.correct"] += offer.eligibility == label["eligibility"]
        actual_checks = {check.key: check.status for check in offer.checks}
        incorrect_checks = [key for key in expected_keys if actual_checks.get(key) != label["checks"][key]]
        extra_checks = sorted(actual_checks.keys() - set(expected_keys))
        metrics["check_accuracy.correct"] += len(expected_keys) - len(incorrect_checks)
        issues[filename] = {
            "fields": field_issues, "calculation_correct": calculated_correct,
            "eligibility_correct": offer.eligibility == label["eligibility"],
            "incorrect_checks": incorrect_checks, "extra_checks": extra_checks,
        }
        unsupported_structured.extend(f"{filename} {issue['field']}: {issue['issue']}"
                                      for issue in field_issues if issue["issue"] in {
                                          "unsupported_value", "wrong_value", "extra_line", "invalid_number",
                                      })
        if not calculated_correct and offer.calculated_total is not None:
            unsupported_structured.append(f"{filename} calculated_total: disagrees with reference")
        unsupported_structured.extend(f"{filename} {key}: check status disagrees with reference"
                                      for key in incorrect_checks if actual_checks.get(key) in {"PASS", "FAIL"})

    correct_decision = output.status == reference["status"] and set(output.selected) == set(reference["selected"])
    abstentions = {"needs_review", "no_eligible_offer"}
    metrics["recommendation_accuracy.correct"] = correct_decision
    metrics["recommendation_accuracy.total"] = 1
    metrics["correct_abstention.correct"] = bool(correct_decision and reference["status"] in abstentions)
    metrics["correct_abstention.total"] = reference["status"] in abstentions
    metrics["false_abstentions"] = output.status in abstentions and reference["status"] not in abstentions
    if not correct_decision and output.selected:
        unsupported_structured.append("decision: unsupported selection under the case rules")

    decision_citations = [citation.model_dump() for citation in output.evidence]
    citations = decision_citations + [citation.model_dump() for offer in output.offers for check in offer.checks
                                      for citation in check.evidence]
    unique = {(item["filename"], item["page"], normalized(item["excerpt"])): item for item in citations}
    invalid = [item for item in unique.values() if not grounded(pages, item)]
    missing_evidence = [required for required in reference["evidence"] if not any(
        cited["filename"] == required["filename"] and cited["page"] == required["page"]
        and grounded(pages, cited) and normalized(required["excerpt"]) in normalized(cited["excerpt"])
        for cited in decision_citations
    )]
    metrics["citation_correctness.correct"] = len(unique) - len(invalid)
    metrics["citation_correctness.total"] = len(unique)
    metrics["decisive_evidence_coverage.correct"] = len(reference["evidence"]) - len(missing_evidence)
    metrics["decisive_evidence_coverage.total"] = len(reference["evidence"])
    return {
        "metrics": dict(metrics), "issues": issues, "invalid_citations": invalid, "missing_decisive_evidence": missing_evidence,
        "unsupported_structured_claims": unsupported_structured, "claim_review": review,
        "decision": {"actual": output.status, "selected": output.selected, "correct": correct_decision},
    }


def aggregate(scored):
    counts = Counter()
    for result in scored:
        counts.update(result["metrics"])
    return {
        **{key: metric(counts[key + ".correct"], counts[key + ".total"]) for key in SCORED_METRICS},
        "extra_lines": counts["extra_lines"], "false_abstentions": counts["false_abstentions"],
        "unsupported_structured_claims": sum(len(result["unsupported_structured_claims"]) for result in scored),
        "reviewed_outputs": sum(result["claim_review"]["status"] == "reviewed" for result in scored),
        "pending_outputs": sum(result["claim_review"]["status"] == "pending" for result in scored),
        "reviewed_unsupported_reason_claims": sum(len(result["claim_review"]["unsupported_claims"]) for result in scored),
    }


def paired(results, left, right):
    shared = [case_id for case_id, case in results.items()
              if "decision" in case["methods"][left] and "decision" in case["methods"][right]]
    changes = {"improved": [], "regressed": [], "both_correct": [], "both_incorrect": []}
    labels = {(False, True): "improved", (True, False): "regressed",
              (True, True): "both_correct", (False, False): "both_incorrect"}
    for case_id in shared:
        pair = results[case_id]["methods"]
        comparison = tuple(pair[method]["decision"]["correct"] for method in (left, right))
        changes[labels[comparison]].append(case_id)
    return {"paired_cases": len(shared), **changes,
            **{method: aggregate([results[case_id]["methods"][method] for case_id in shared]) for method in (left, right)}}


def score(split_dir, run_path, output, reviews_path=None):
    run = read_json(run_path)
    reviews = read_json(reviews_path) if reviews_path else {}
    cases = load_cases(split_dir)
    pages_by_case, fingerprints, source_errors = input_snapshot(split_dir, cases)
    manifest = [case.model_dump(mode="json") for case in cases]
    if (run["split"] != split_dir.name or run["manifest"] != manifest
            or run["input_fingerprints"] != fingerprints or run["source_errors"] != source_errors):
        raise ValueError("Score input does not match the run's corpus snapshot.")
    labels = read_json(split_dir / "references.json")
    report = {
        "split": split_dir.name, "settings": run["settings"], "case_count": len(cases),
        "actual_api_usage": usage([call for case in run["cases"].values() for call in case["calls"]]),
        "cases": {},
    }
    by_method = {method: {"runs": [], "calls": [], "scored": []} for method in METHODS}
    investigation_outcomes = Counter()
    for case in cases:
        case_id = case.case_id
        reference = labels[case_id]
        recorded = run["cases"].get(case_id, {"calls": [], "methods": {}})
        report["cases"][case_id] = case_report = {
            "scenario": reference["scenario"], "expected_status": reference["status"], "expected_selection": reference["selected"],
            "methods": {},
        }
        for method in METHODS:
            record = recorded["methods"].get(method, {"status": "unattempted"})
            method_data = by_method[method]
            method_data["runs"].append(record)
            stages = {"A": ("direct",), "B": ("extraction:",), "C": ("extraction:", "investigation")}
            method_data["calls"].extend(call for call in recorded["calls"] if call["stage"].startswith(stages[method]))
            result = dict(record)
            if record["status"] == "completed":
                result = score_output(record["output"], reference, pages_by_case[case_id],
                                      check_keys(case.requirements), adjudicate(reviews, case_id, method))
                method_data["scored"].append(result)
                result = {"status": "completed", **result}
            if method == "C":
                investigation_outcomes[record.get("investigation", record["status"])] += 1
                result["investigation"] = record.get("investigation")
            case_report["methods"][method] = result
    report["methods"] = {
        method: {"runs": dict(Counter(record["status"] for record in data["runs"])),
                 "latency": latency(data["runs"]), "logical_usage": usage(data["calls"]), **aggregate(data["scored"])}
        for method, data in by_method.items()
    }
    report["investigation_outcomes"] = dict(investigation_outcomes)
    report["paired"] = {left + "/" + right: paired(report["cases"], left, right)
                        for left, right in (("A", "B"), ("A", "C"), ("B", "C"))}
    report["all_methods_completed"] = sum(all("decision" in result for result in case["methods"].values())
                                          for case in report["cases"].values())
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, report)
    summary = {method: result["runs"] for method, result in report["methods"].items()}
    print(json.dumps(summary))
    return report
