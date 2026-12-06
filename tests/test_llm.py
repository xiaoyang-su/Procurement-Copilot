from types import SimpleNamespace
import json
import httpx
import pytest
from google import genai
from pydantic import ValidationError

from procurement_copilot.comparison_lookup import ComparisonLookup
from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.llm import ask_comparison, ask_quote_evidence, extract_quote, summarize
from procurement_copilot.pdf_parser import PageText


def test_llm_calls_use_structured_schema_and_ignore_invalid_pages(make_quote):
    q = make_quote(items=[("Monitor", "20", "10"), ("Stand", "20", None)])
    q.supplier.page = 9
    q.line_items[0].unit_price.page = 2
    q.line_items[1].quantity.page = 9
    q.line_items[1].unit_price.page = 1
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(text=q.model_dump_json() if len(calls) == 1 else "Review the quoted terms.")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result = extract_quote(client, [PageText(1, "Acme quote"), PageText(2, "Monitor unit price")])
    assert result.supplier.page is None
    assert [item.description.value for item in result.line_items] == ["Monitor", "Stand"]
    assert result.line_items[0].unit_price.page == 2
    assert result.line_items[1].quantity.page is None
    assert result.line_items[1].unit_price.value is None
    assert result.line_items[1].unit_price.page is None
    assert calls[0]["config"].response_schema is type(q)
    assert calls[0]["config"].response_mime_type == "application/json"
    assert "[PAGE 1]" in calls[0]["contents"]
    assert summarize(client, [{"supplier": "Acme"}], False) == "Review the quoted terms."
    assert '"price_comparison_allowed": false' in calls[1]["contents"]
    assert "Write the summary in English." in calls[1]["config"].system_instruction


@pytest.mark.parametrize("text,expected", [(None, ValueError), ("not json", ValidationError)])
def test_missing_or_malformed_extraction(text, expected):
    client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: SimpleNamespace(text=text)))
    with pytest.raises(expected):
        extract_quote(client, [PageText(1, "Quotation")])


def test_real_sdk_builds_vertex_structured_request(monkeypatch, make_quote):
    q = make_quote()
    requests = []

    def send(self, request, **kwargs):
        requests.append(request)
        return httpx.Response(200, request=request, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": q.model_dump_json()}]},
                            "finishReason": "STOP"}]
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    client = genai.Client(vertexai=True, api_key="test-key")
    result = extract_quote(client, [PageText(1, "Acme quote")])
    payload = json.loads(requests[0].content)
    assert requests[0].url.host == "aiplatform.googleapis.com"
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    schema = payload["generationConfig"]["responseSchema"]
    assert "line_items" in schema["required"]
    assert set(schema["properties"]["line_items"]["items"]["properties"]) == {
        "description", "quantity", "unit_price",
    }
    assert result.supplier.value == "Acme"
    assert result.line_items[0].unit_price.value == "10.00"


@pytest.mark.parametrize("final_succeeds", [True, False])
def test_real_sdk_round_trips_evidence_call_with_mocked_transport(monkeypatch, make_quote, final_succeeds):
    lookup = QuoteEvidence([("acme.pdf", [PageText(1, "Shipping: USD 40.00")],
                             ReviewedQuote(make_quote(shipping="40")))])
    quote = lookup.catalog[0]
    requests = []
    call = {"name": "get_quote_evidence", "args": {"quote_id": quote["quote_id"], "field": "shipping"}}

    def send(self, request, **kwargs):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            part = {"functionCall": call, "thoughtSignature": "dGVzdA=="}
        elif final_succeeds:
            part = {"text": "Acme lists a shipping charge of 40."}
        else:
            raise httpx.ConnectError("simulated connection failure", request=request)
        return httpx.Response(200, request=request, json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    answer = ask_quote_evidence(
        genai.Client(vertexai=True, api_key="test-key"), lookup, "Where does Acme state shipping?",
    )
    assert len(requests) == 2
    first, second = requests
    assert "Answer in English" in first["systemInstruction"]["parts"][0]["text"]
    declarations = first["tools"][0]["functionDeclarations"]
    assert [declaration["name"] for declaration in declarations] == ["get_quote_evidence"]
    properties = declarations[0]["parameters"]["properties"]
    assert properties["quote_id"]["enum"] == [quote["quote_id"]]
    assert properties["line_id"]["enum"] == [quote["lines"][0]["line_id"]]
    assert {"shipping", "unit_price"} <= set(properties["field"]["enum"])
    assert set(properties) == {"quote_id", "field", "line_id"}
    assert second["toolConfig"]["functionCallingConfig"]["mode"] == "NONE"
    assert second["contents"][1]["parts"][0] == {"functionCall": call, "thoughtSignature": "dGVzdA=="}
    payload = second["contents"][2]["parts"][0]["functionResponse"]
    assert payload["name"] == "get_quote_evidence"
    assert payload["response"] == answer.results[0]
    assert payload["response"]["excerpt"] == "Shipping: USD 40.00"
    assert answer.status == ("answered" if final_succeeds else "failed")
    assert answer.text == ("Acme lists a shipping charge of 40." if final_succeeds else None)


@pytest.mark.parametrize("select_quote", [False, True])
def test_real_sdk_round_trips_comparison_call_with_mocked_transport(monkeypatch, make_quote, select_quote):
    lookup = ComparisonLookup(
        [("a.pdf", make_quote()), ("b.pdf", make_quote(shipping=None)), ("c.pdf", make_quote())],
        confirmed=True,
    )
    ids = [entry["quote_id"] for entry in lookup.catalog]
    call = {"name": "get_comparison_result"}
    if select_quote:
        call["args"] = {"quote_id": ids[1]}
    requests = []

    def send(self, request, **kwargs):
        requests.append(json.loads(request.content))
        part = ({"functionCall": call, "thoughtSignature": "dGVzdA=="} if len(requests) == 1
                else {"text": "The second quote has no shipping amount."})
        return httpx.Response(200, request=request, json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    answer = ask_comparison(
        genai.Client(vertexai=True, api_key="test-key"), lookup, "Why is ranking unavailable?",
    )
    first, second = requests
    declaration, = first["tools"][0]["functionDeclarations"]
    assert declaration["name"] == "get_comparison_result"
    assert not declaration["parameters"].get("required")
    assert declaration["parameters"]["properties"]["quote_id"]["enum"] == ids
    assert second["contents"][1]["parts"][0] == {"functionCall": call, "thoughtSignature": "dGVzdA=="}
    response = second["contents"][2]["parts"][0]["functionResponse"]
    assert response["name"] == "get_comparison_result"
    assert response["response"] == answer.results[0]
    facts = response["response"]
    assert facts["blockers"][0]["field"] == "shipping"
    assert facts["blockers"][0]["quote"]["file_name"] == "b.pdf"
    assert facts["ranking_available"] is False
    assert len(facts["breakdowns"]) == int(select_quote)
    assert answer.status == "answered"
