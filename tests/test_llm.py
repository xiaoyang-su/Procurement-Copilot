from types import SimpleNamespace
import json
import httpx
import pytest
from google import genai
from pydantic import ValidationError

from procurement_copilot.llm import extract_quote, summarize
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
