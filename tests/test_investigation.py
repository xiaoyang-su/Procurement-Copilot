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
from procurement_copilot.investigation import investigate
from procurement_copilot.pdf_parser import PageText
from procurement_copilot.requirements import ProcurementRequirements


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
        assert request.extensions["timeout"]["read"] == 10
        contents = payload["contents"]
        turn = len(requests)
        if turn == 1:
            assert [d["name"] for d in payload["tools"][0]["functionDeclarations"]] == [
                "get_quote_evidence", "get_comparison_result", "get_requirements_result",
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


@pytest.mark.parametrize("overlarge_batch", [False, True])
def test_investigation_budgets_prevent_extra_dispatch(snapshot, overlarge_batch):
    attempts = []
    context = snapshot()
    quote_id = context[0].catalog[0]["quote_id"]
    lookup = call("get_quote_evidence", quote_id=quote_id, field="delivery")

    def generate_content(*, config, **kwargs):
        attempts.append(config.tool_config.function_calling_config.mode)
        size = 7 if overlarge_batch else 2
        return candidate(*([lookup] * size))

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    answer = investigate(client, *context, "Investigate.")
    assert answer.status == "budget_exhausted"
    assert not answer.findings
    assert len(answer.trace) == (0 if overlarge_batch else 6)
    assert attempts == (["AUTO"] if overlarge_batch else ["AUTO", "AUTO", "AUTO", "NONE"])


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
    assert "Private diagnostic" not in repr(answer)
