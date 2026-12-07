import json
from types import SimpleNamespace

import httpx
import pytest
from google import genai
from google.genai import types

from procurement_copilot.comparison_lookup import ComparisonLookup
from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.decision import evaluate_decision
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.models import ExtractedField
from procurement_copilot.investigation import (
    DELIVERY_SEARCH_QUERY, MAX_MODEL_REQUESTS, MAX_TOOL_ATTEMPTS, REQUEST_TIMEOUT_MS, delivery_targets, investigate,
    investigate_delivery, reextract_delivery, search_document, simulate_delivery,
)
from procurement_copilot.pdf_parser import PageText
from procurement_copilot.requirements import ProcurementRequirements


WHOLE_ORDER_EXPEDITED = (
    "Expedited delivery for the entire order is 5 business days with no additional charge "
    "for orders containing at least 20 units of 24-inch Full HD office monitor."
)


@pytest.fixture
def snapshot(make_quote):
    def make(*, quoted_total="200.00", warranty=None, delivery="10 business days", with_requirements=True):
        items = []
        for index, (supplier, unit_price, total, lead_time) in enumerate([
            ("Blue", "10.00", quoted_total, delivery), ("Red", "11.00", "220.00", "5 business days"),
        ]):
            quote = make_quote(supplier, [("Monitor", "20", unit_price)], quoted_total=total,
                               delivery=lead_time, warranty=warranty)
            page = PageText(1, "\n".join([
                f"Supplier: {supplier}", "Currency: USD", "Product: Monitor", "Quantity: 20", f"Unit price: {unit_price}",
                "Shipping: 0.00", "Tax: 0.00", "Other charges: 0.00", f"Quoted total: {total}",
                f"Delivery: {lead_time}" if lead_time else "", f"Warranty: {warranty}" if warranty else "",
            ]))
            # Matching filenames make the shared positional IDs necessary.
            items.append(("offer.pdf", [page], ReviewedQuote(quote)))
        evidence = QuoteEvidence(items)
        comparison = ComparisonLookup([(name, review.quote) for name, _, review in items],
                                      quote_ids=[entry["quote_id"] for entry in evidence.catalog])
        requirements = ProcurementRequirements.model_validate({
            "products": [{"description": "Monitor", "quantity": 20}], "currency": "USD",
            "max_budget": 250, "max_delivery": {"days": 7, "unit": "business_days"},
        }) if with_requirements else None
        return evidence, comparison, requirements, evaluate_decision(requirements, items) if requirements else None
    return make


@pytest.fixture
def expedited_scenario(make_quote):
    descriptions = ["24-inch Full HD office monitor", "Adjustable desktop monitor stand"]
    specs = [
        ("BluePeak Business Tech", ["172.00", "25.00"], "40.00", "3980.00", "10 business days", "36 months"),
        ("Cedar Workplace Systems", ["179.00", "24.00"], "0.00", "4060.00", "7 business days", "24 months"),
        ("Northstar Office Supply", ["165.00", "20.00"], "300.00", "4000.00", "5 business days", "12 months"),
    ]
    items = []
    for supplier, prices, shipping, total, delivery, warranty in specs:
        quote = make_quote(supplier, list(zip(descriptions, ["20", "20"], prices)),
                           shipping=shipping, quoted_total=total, delivery=delivery, warranty=warranty)
        lines = [f"Supplier: {supplier}", "Currency: USD"]
        for description, price in zip(descriptions, prices):
            lines.extend([f"Product: {description}", "Quantity: 20", f"Unit price: {price}", ""])
        lines.extend([f"Shipping cost: {shipping}", "Tax: 0.00", "Other charges: 0.00",
                      f"Total price: {total}", f"Delivery: {delivery}", f"Warranty: {warranty}"])
        pages = [PageText(1, "\n".join(lines)), PageText(2, "Commercial terms and conditions."),
                 PageText(3, WHOLE_ORDER_EXPEDITED if supplier == "BluePeak Business Tech" else "")]
        items.append((supplier.lower().replace(" ", "-") + ".pdf", pages, ReviewedQuote(quote)))
    evidence = QuoteEvidence(items)
    comparison = ComparisonLookup([(name, review.quote) for name, _, review in items],
                                  quote_ids=[entry["quote_id"] for entry in evidence.catalog])
    requirements = ProcurementRequirements.model_validate({
        "products": [{"description": descriptions[0], "quantity": 20},
                     {"description": descriptions[1], "quantity": 20}],
        "currency": "USD", "max_budget": 4100,
        "max_delivery": {"days": 7, "unit": "business_days"}, "minimum_warranty_months": 24,
    })
    decision = evaluate_decision(requirements, items)
    return items, evidence, comparison, requirements, decision


def test_unified_question_can_search_verify_and_simulate_delivery(expedited_scenario):
    items, evidence, comparison, requirements, decision = expedited_scenario
    assert decision.status == "recommended"
    assert decision.offers[decision.selected[0]].supplier == "Cedar Workplace Systems"
    assert delivery_targets(requirements, decision) == (0,)
    blue_id = evidence.catalog[0]["quote_id"]
    def response(*, contents, config, **kwargs):
        if len(contents) == 1:
            return candidate(call("search_document", quote_id=blue_id, query="expedited delivery"))
        tool_reply = contents[-1].parts[0].function_response.response
        if "hits" in tool_reply:
            hit_ids = [hit["hit_id"] for hit in tool_reply["hits"]]
            return candidate(call("reextract_field", quote_id=blue_id, field="delivery", hit_ids=hit_ids))
        if tool_reply["status"] == "verified":
            return candidate(call("simulate_correction", candidate_id=tool_reply["candidate_id"]))
        return finish("answered", "r1", "r2", "r3")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=response))
    answer = investigate(client, evidence, comparison, requirements, decision, "Investigate expedited delivery.")
    assert answer.status == "answered", answer.trace
    assert [entry.tool for entry in answer.trace] == ["search_document", "reextract_field", "simulate_correction"]
    search, extraction, simulation = [finding.result for finding in answer.findings]
    assert search["hits"][0]["page"] == 3
    assert extraction["status"] == "verified"
    assert (extraction["days"], extraction["unit"], extraction["confirmed_quantity"]) == (5, "business days", "20")
    assert extraction["no_additional_charge"]
    assert simulation["decision"] == "recommended"
    assert simulation["selected"][0]["supplier"] == "BluePeak Business Tech"
    assert simulation["selected"][0]["total"] == "3980.00"
    assert simulation["savings"] == "80.00"
    assert simulation["page"] == 3
    assert items[0][2].quote.delivery.value == "10 business days"
    assert decision.offers[decision.selected[0]].supplier == "Cedar Workplace Systems"


@pytest.mark.parametrize(("second_target", "outcome"), [
    ("no_matches", "new_evidence"), ("verified", "new_evidence"),
    ("conflict", "conflict"), ("omitted", "failed"),
])
def test_delivery_workflow_uses_all_target_results(expedited_scenario, second_target, outcome):
    items, evidence, comparison, requirements, _ = expedited_scenario
    _, pages, review = items[2]
    review.quote.warranty.value = "24 months"
    review.quote.delivery.value = "9 business days"
    pages[0] = PageText(1, pages[0].text.replace("12 months", "24 months").replace("5 business days", "9 business days"))
    if second_target in {"verified", "conflict"}:
        pages[2] = PageText(3, WHOLE_ORDER_EXPEDITED)
    if second_target == "conflict":
        pages.append(PageText(4, "Expedited delivery costs USD 150."))
    decision = evaluate_decision(requirements, items)
    targets = delivery_targets(requirements, decision)
    assert targets == (0, 2)

    def response(*, contents, config, **kwargs):
        if len(contents) == 1:
            ids = json.loads(contents[0].parts[0].text)["target_quote_ids"]
            if second_target == "omitted":
                ids = ids[:1]
            return candidate(*(call("search_document", quote_id=quote_id, query=DELIVERY_SEARCH_QUERY) for quote_id in ids))
        if len(contents) == 3:
            results = [part.function_response.response for part in contents[-1].parts]
            return candidate(*(call("reextract_field", quote_id=result["quote_id"], field="delivery",
                                     hit_ids=[hit["hit_id"] for hit in result["hits"]])
                               for result in results if result["hits"]))
        return finish("answered", "r1")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=response))
    result = investigate_delivery(client, evidence, comparison, requirements, decision, items, targets)
    assert result.outcome == outcome
    if outcome == "new_evidence":
        assert result.revised.selected == (0,)
        expected_corrections = (0, 2) if second_target == "verified" else (0,)
        assert tuple(record["quote_index"] for record in result.corrections) == expected_corrections
        if second_target == "verified":
            assert result.revised.offers[2].eligibility == "PASS"
    else:
        assert result.revised is None and not result.corrections
    assert review.quote.delivery.value == "9 business days"


@pytest.mark.parametrize(("change", "expected"), [
    ("fee", "fee_unverified"),
    ("fee_exception", "fee_unverified"),
    ("quantity", "quantity_not_met"),
    ("malformed_quantity", "quantity_unverified"),
    ("unit", "verified"),
    ("conflict", "conflicting_terms"),
    ("missing", "no_matches"),
])
def test_reextraction_requires_verified_scope_quantity_fee_and_consistent_terms(expedited_scenario, change, expected):
    items, evidence, _, requirements, decision = expedited_scenario
    blue_id = evidence.catalog[0]["quote_id"]
    if change == "fee":
        items[0][1][2] = PageText(3, items[0][1][2].text.replace("no additional charge", "an additional fee"))
    elif change == "fee_exception":
        items[0][1][2] = PageText(3, items[0][1][2].text.replace(
            "no additional charge", "no additional charge unless a surcharge applies",
        ))
    elif change == "quantity":
        items[0][1][0] = PageText(1, items[0][1][0].text.replace("Quantity: 20", "Quantity: 19", 1))
        items[0][2].quote.line_items[0].quantity = ExtractedField(value="19", page=1)
        evidence = QuoteEvidence(items)
    elif change == "malformed_quantity":
        items[0][1][2] = PageText(3, WHOLE_ORDER_EXPEDITED.replace("20 units", "2,,0 units"))
    elif change == "unit":
        items[0][1][2] = PageText(3, items[0][1][2].text.replace("5 business days", "5 calendar days"))
    elif change == "conflict":
        items[0][1][2] = PageText(3, items[0][1][2].text + "\nExpedited delivery is 3 business days for monitor orders of at least 20 units with no additional charge.")
    elif change == "missing":
        items[0][1][2] = PageText(3, "Standard commercial terms.")
    hit_records = {}
    candidates = {}
    ids = {entry["quote_id"]: index for index, entry in enumerate(evidence.catalog)}
    blue_id = evidence.catalog[0]["quote_id"]
    query = "purple unicorn" if change == "missing" else "expedited delivery"
    search = search_document({"quote_id": blue_id, "query": query}, ids, items, hit_records)
    if change == "missing":
        assert search["status"] == "no_matches"
        return
    page_hits = [hit["hit_id"] for hit in search["hits"] if hit["page"] == 3]
    assert page_hits
    extracted = reextract_delivery({"quote_id": blue_id, "field": "delivery", "hit_ids": page_hits},
                                   ids, requirements, hit_records, candidates, evidence, items)
    assert extracted["status"] == expected
    if change == "unit":
        assert not extracted["meets_delivery_limit"]
        simulated = simulate_delivery({"candidate_id": extracted["candidate_id"]}, candidates, requirements,
                                      decision, items, list(ids))
        assert simulated["status"] == "candidate_not_applicable"
    else:
        assert not candidates


@pytest.mark.parametrize("unsafe_clause", [
    "Expedited delivery applies only to 24-inch Full HD office monitor orders of at least 20 units.\n"
    "Delivery is 5 business days with no additional charge.\nStands ship on the standard schedule.",
    "Standard shipping: no additional charge.\n"
    "Expedited delivery for the entire order is 5 business days. Expedited shipping costs USD 150.",
    "Expedited delivery is unavailable for the entire order.\n"
    "Returns accepted within 5 business days with no additional charge.",
    "Expedited delivery for the entire order is 5 business days with no additional charge. "
    "A freight surcharge of USD 150 applies.",
    "Expedited delivery for the entire order is 5 business days with no additional charge.\n"
    "Subject to availability at the time of purchase.",
    "Expedited delivery for the entire order is 5 business days with no additional charge\n"
    "for orders containing at least 25 units of 24-inch Full HD office monitor.",
])
def test_disconnected_or_qualified_delivery_language_cannot_change_recommendation(expedited_scenario, unsafe_clause):
    items, evidence, _, requirements, decision = expedited_scenario
    items[0][1][2] = PageText(3, unsafe_clause)
    ids = {entry["quote_id"]: index for index, entry in enumerate(evidence.catalog)}
    quote_id = evidence.catalog[0]["quote_id"]
    hits, candidates = {}, {}
    search = search_document({"quote_id": quote_id, "query": "expedited delivery"}, ids, items, hits)
    result = reextract_delivery({"quote_id": quote_id, "field": "delivery",
                                 "hit_ids": [hit["hit_id"] for hit in search["hits"]]},
                                ids, requirements, hits, candidates, evidence, items)
    assert result["status"] in {"scope_unverified", "fee_unverified", "conflicting_terms"}
    assert not candidates
    assert decision.offers[decision.selected[0]].supplier == "Cedar Workplace Systems"


@pytest.mark.parametrize("later_clause", [
    "Expedited delivery update: expedited delivery is 9 business days and costs USD 150.",
    "Expedited delivery for the entire order is 5 business days with an extra charge of USD 150.",
    "Freight surcharge: USD 150.",
])
def test_omitting_other_pages_from_search_hits_does_not_hide_delivery_conflicts(expedited_scenario, later_clause):
    items, evidence, _, requirements, _ = expedited_scenario
    items[0][1].append(PageText(4, later_clause))
    ids = {entry["quote_id"]: index for index, entry in enumerate(evidence.catalog)}
    quote_id = evidence.catalog[0]["quote_id"]
    hits, candidates = {}, {}
    # This narrow search and the model's selection contain only the favorable clause.
    search = search_document({"quote_id": quote_id, "query": "24-inch Full HD office monitor"}, ids, items, hits)
    selected = [hit["hit_id"] for hit in search["hits"] if hit["page"] == 3]
    assert selected
    result = reextract_delivery({"quote_id": quote_id, "field": "delivery", "hit_ids": selected},
                                ids, requirements, hits, candidates, evidence, items)
    assert result == {"status": "conflicting_terms", "evidence": [
        {"page": 3, "excerpt": WHOLE_ORDER_EXPEDITED}, {"page": 4, "excerpt": later_clause},
    ]}
    assert not candidates


def test_search_and_simulation_reject_forged_or_cross_quote_ids(expedited_scenario):
    items, evidence, _, requirements, decision = expedited_scenario
    ids = {entry["quote_id"]: index for index, entry in enumerate(evidence.catalog)}
    hits = {}
    blue, cedar = evidence.catalog[:2]
    result = search_document({"quote_id": blue["quote_id"], "query": "expedited delivery"}, ids, items, hits)
    hit_id = next(hit["hit_id"] for hit in result["hits"] if hit["page"] == 3)
    candidates = {}
    assert reextract_delivery({"quote_id": cedar["quote_id"], "field": "delivery", "hit_ids": [hit_id]},
                              ids, requirements, hits, candidates, evidence, items)["status"] == "invalid_arguments"
    assert simulate_delivery({"candidate_id": "forged"}, candidates, requirements, decision, items,
                             list(ids))["status"] == "invalid_arguments"


def candidate(*parts):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=list(parts)), finish_reason="STOP",
    )])


def call(name, **args):
    return types.Part.from_function_call(name=name, args=args)


def finish(outcome, *ids):
    return candidate(types.Part(text=json.dumps({"outcome": outcome, "result_ids": list(ids)})))


def mock_client(*responses):
    queue = iter(responses)
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: next(queue)))


def test_vertex_round_trip_preserves_tool_history_and_follows_the_cheapest_offer(monkeypatch, snapshot):
    evidence, comparison, requirements, decision = snapshot()
    requests = []

    def function_call(name, **args):
        return {"functionCall": {"id": f"call-{name}-{args.get('view', '')}", "name": name, "args": args},
                "thoughtSignature": "dGVzdA=="}

    def send(self, request, **kwargs):
        payload = json.loads(request.content)
        requests.append(payload)
        assert request.url.host == "aiplatform.googleapis.com"
        assert request.extensions["timeout"]["read"] == REQUEST_TIMEOUT_MS / 1000
        contents = payload["contents"]
        turn = len(requests)
        if turn == 1:
            assert [d["name"] for d in payload["tools"][0]["functionDeclarations"]] == [
                "get_quote_evidence", "get_comparison_result", "get_requirements_result",
                "search_document", "reextract_field", "simulate_correction",
            ]
            parts = [function_call("get_comparison_result", intent="lowest")]
        elif turn == 2:
            prior = contents[-2]["parts"][0]
            assert prior == function_call("get_comparison_result", intent="lowest")
            reply = contents[-1]["parts"][0]["functionResponse"]
            assert reply["id"] == prior["functionCall"]["id"]
            result = reply["response"]
            assert result["breakdowns"][0]["calculated_total"] == "200.00"
            assert result["result_id"] == "r1"
            cheapest = result["ranked_groups"][0][0]["quote_id"]
            parts = [function_call("get_requirements_result", view="offer", quote_id=cheapest),
                     function_call("get_quote_evidence", field="delivery", quote_id=cheapest),
                     function_call("get_requirements_result", view="decision")]
        else:
            observed = [part["functionResponse"]["response"] for part in contents[-1]["parts"]]
            assert observed[0]["offer"]["eligibility"] == "FAIL"
            assert observed[1]["excerpt"] == "Delivery: 10 business days"
            assert observed[2]["offers"][0]["supplier"] == "Red"
            parts = [{"text": '```json\n{"outcome":"answered","result_ids":["r1","r2","r3","r4"]}\n```'}]
        return httpx.Response(200, request=request, json={
            "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    with genai.Client(vertexai=True, api_key="test-key") as client:
        answer = investigate(client, evidence, comparison, requirements, decision, "Investigate the cheapest offer.")

    assert answer.status == "answered"
    assert [step.turn for step in answer.trace] == [1, 2, 2, 2]
    assert [step.result_id for step in answer.trace] == ["r1", "r2", "r3", "r4"]
    assert answer.findings[2].result["file_name"] == "offer.pdf"
    assert answer.findings[2].result["page"] == 1
    assert answer.findings[3].result["offers"][0]["total"] == "220.00"


@pytest.mark.parametrize("outcome", ["unsupported", "clarify"])
def test_outcomes_without_claims(snapshot, outcome):
    answer = investigate(mock_client(finish(outcome)), *snapshot(), "A question")
    assert answer.status == outcome
    assert not answer.findings and not answer.trace


@pytest.mark.parametrize("completion", [
    finish("answered"), finish("answered", "r99"), finish("answered", "r1", "r1"),
    finish("unsupported", "r1"), candidate(types.Part(text='{"outcome":"answered","result_ids":["r1"],"fact":"invented"}')),
])
def test_unverified_completion_is_discarded(snapshot, completion):
    client = mock_client(candidate(call("get_comparison_result", intent="lowest")), completion)
    answer = investigate(client, *snapshot(), "What is the price?")
    assert answer.status == "invalid_response"
    assert not answer.findings
    assert len(answer.trace) == 1


def test_surfaces_missing_and_conflicting_evidence_even_if_model_omits_it(snapshot):
    context = snapshot(quoted_total="205.00", delivery=None, with_requirements=False)
    quote_id = context[0].catalog[0]["quote_id"]
    client = mock_client(candidate(
        call("get_quote_evidence", quote_id=quote_id, field="quoted_total"),
        call("get_comparison_result", intent="totals", quote_ids=[quote_id], total_kind="both"),
        call("get_quote_evidence", quote_id=quote_id, field="delivery"),
        call("get_requirements_result", view="decision"),
    ), finish("answered", "r1"))
    answer = investigate(client, *context, "Check the total, delivery, and decision.")
    assert answer.status == "partial"
    quote = answer.findings[1].result["breakdowns"][0]
    assert (quote["quoted_total_status"], quote["calculated_total"], quote["quoted_total"]["amount"]) == (
        "mismatch", "200.00", "205.00",
    )
    assert [finding.result["status"] for finding in answer.findings] == [
        "verified", "ok", "missing_value", "requirements_missing",
    ]


def test_invalid_and_failed_tools_are_reported_and_can_recover(monkeypatch, snapshot):
    context = snapshot()
    evidence = context[0]
    first, second = evidence.catalog

    def broken_tool(args):
        raise RuntimeError("Private diagnostic")

    monkeypatch.setattr(context[1], "answer_price_question", broken_tool)
    client = mock_client(candidate(
        call("purchase", quote_id=first["quote_id"]),
        call("get_requirements_result", view="offer", quote_id="stale"),
        call("get_quote_evidence", quote_id=first["quote_id"], field="quantity", line_id=second["lines"][0]["line_id"]),
        call("get_comparison_result", intent="lowest"),
        call("get_comparison_result", intent="lowest"),
    ), candidate(call("get_quote_evidence", quote_id=first["quote_id"], field="delivery")), finish("partial", "r6"))

    answer = investigate(client, *context, "Investigate price and delivery.")
    assert answer.status == "partial"
    assert [step.status for step in answer.trace] == [
        "unknown_tool", "invalid_arguments", "invalid_arguments", "tool_error", "duplicate_call", "verified",
    ]
    assert "Private diagnostic" not in repr(answer)


@pytest.mark.parametrize("limit", ["oversized batch", "tool attempts", "model requests"])
def test_investigation_budgets_prevent_extra_dispatch(snapshot, limit):
    attempts = []
    context = snapshot()
    quote_id = context[0].catalog[0]["quote_id"]
    lookup = call("get_quote_evidence", quote_id=quote_id, field="delivery")

    def generate_content(*, config, **kwargs):
        attempts.append(config.tool_config.function_calling_config.mode)
        size = {"oversized batch": MAX_TOOL_ATTEMPTS + 1, "tool attempts": MAX_TOOL_ATTEMPTS, "model requests": 1}[limit]
        return candidate(*([lookup] * size))

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    answer = investigate(client, *context, "Investigate.")
    assert answer.status == "budget_exhausted"
    assert not answer.findings
    if limit == "oversized batch":
        assert not answer.trace and attempts == ["AUTO"]
    elif limit == "tool attempts":
        assert len(answer.trace) == MAX_TOOL_ATTEMPTS and attempts == ["AUTO", "NONE"]
    else:
        open_turns = min(MAX_MODEL_REQUESTS - 1, MAX_TOOL_ATTEMPTS)
        assert len(answer.trace) == open_turns and attempts == ["AUTO"] * open_turns + ["NONE"]


@pytest.mark.parametrize(("failure", "status"), [(None, "model_error"), (httpx.ReadTimeout, "timeout")])
def test_vertex_failure_is_bounded_and_reports_a_safe_status(monkeypatch, snapshot, failure, status):
    requests = []

    def send(self, request, **kwargs):
        requests.append(request)
        if failure:
            raise failure("Private diagnostic", request=request)
        return httpx.Response(503, request=request, json={"error": {"code": 503, "message": "Private diagnostic"}})

    monkeypatch.setattr(httpx.Client, "send", send)
    with genai.Client(vertexai=True, api_key="test-key") as client:
        answer = investigate(client, *snapshot(), "Investigate.")
    assert len(requests) == 1
    assert answer.status == answer.trace[0].status == status
    if failure:
        assert "ReadTimeout" in answer.trace[0].diagnostic
    else:
        assert "HTTP 503" in answer.trace[0].diagnostic
    assert "Private diagnostic" not in repr(answer)
