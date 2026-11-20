from types import SimpleNamespace
import json
import httpx
import pytest
from google import genai
from pydantic import ValidationError

from llm import extract_quote, summarize
from pdf_parser import PageText
from test_app import quote


def test_llm_calls_use_structured_schema_and_ignore_invalid_pages():
    q = quote("Acme", "10", "0", "200", "5 days", "12 months")
    q.supplier.page = 9
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(text=q.model_dump_json() if len(calls) == 1 else "Review the quoted terms.")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result = extract_quote(client, [PageText(1, "Acme quote")])
    assert result.supplier.page is None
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


def test_real_sdk_builds_vertex_structured_request(monkeypatch):
    q = quote("Acme", "10", "0", "200", "5 days", "12 months")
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
    assert "responseSchema" in payload["generationConfig"]
    assert result.supplier.value == "Acme"
