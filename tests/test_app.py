import json
from pathlib import Path
from types import SimpleNamespace

import dotenv
import pytest
from google import genai
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app.py"
MONITOR = "24-inch Full HD office monitor"
STAND = "Adjustable desktop monitor stand"


@pytest.fixture(autouse=True)
def ignore_local_dotenv(monkeypatch):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda: False)


@pytest.fixture
def sample_quotes(make_quote):
    return [
        make_quote(
            "BluePeak Business Tech", [(MONITOR, "20", "172.00"), (STAND, "20", "25.00")],
            shipping="40.00", quoted_total="3980.00", delivery="10 business days",
            warranty="36 months", payment_terms="50% deposit; balance on delivery",
        ),
        make_quote(
            "Cedar Workplace Systems", [(MONITOR, "20", "179.00"), (STAND, "20", "24.00")],
            quoted_total="4060.00", delivery="7 business days", warranty="24 months",
            payment_terms="Net 15",
        ),
        make_quote(
            "Northstar Office Supply", [(STAND, "20", "20.00"), (MONITOR, "20", "165.00")],
            shipping="300.00", quoted_total="4000.00",
        ),
    ]


def analyze_samples(monkeypatch, quotes):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    extraction_inputs = []
    summary_inputs = []

    def generate_content(*, contents, config, **kwargs):
        if config.response_schema is not None:
            extraction_inputs.append(contents)
            return SimpleNamespace(text=quotes[len(extraction_inputs) - 1].model_dump_json())
        summary_inputs.append(json.loads(contents))
        return SimpleNamespace(text="Review the extracted prices and terms.")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(genai, "Client", lambda **kwargs: client)
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.button[0].click().run()
    app.checkbox[0].check().run()
    app.button[1].click().run()
    assert not app.exception
    assert not app.error
    assert len(extraction_inputs) == 3
    assert len(summary_inputs) == 1
    return app, extraction_inputs, summary_inputs[0]


def test_sample_workflow_with_simulated_gemini(monkeypatch, sample_quotes):
    app, extraction_inputs, summary = analyze_samples(monkeypatch, sample_quotes)
    for document, quote in zip(extraction_inputs, sample_quotes):
        assert f"[PAGE 1]\nSUPPLIER QUOTATION\nSupplier: {quote.supplier.value}" in document
        assert document.count("Product:") == 2
        assert document.count("Shipping cost:") == 1
        assert f"Shipping cost: {quote.shipping.value}\nTax: 0.00\nOther charges: 0.00" in document
        assert f"Total price: {quote.quoted_total.value}" in document
        blocks = [
            f"Product: {item.description.value}\nQuantity: 20\nUnit price: {item.unit_price.value}"
            for item in quote.line_items
        ]
        assert document.index(blocks[0]) < document.index(blocks[1])

    assert [metric.value for metric in app.metric] == ["USD 3,980.00", "USD 4,060.00", "USD 4,000.00"]
    assert [metric.delta for metric in app.metric if metric.delta] == ["Lowest calculated total"]
    assert app.metric[0].label == "BluePeak Business Tech"
    assert app.metric[0].delta == "Lowest calculated total"
    assert len(app.dataframe) == 4
    assert app.dataframe[0].value.loc["Shipping", "1. BluePeak Business Tech"] == "40.00 · p. 1"
    assert app.dataframe[1].value.iloc[0].to_dict() == {
        "Product": f"{MONITOR} · p. 1",
        "Quantity": "20 · p. 1",
        "Unit price": "172.00 · p. 1",
        "Calculated subtotal": "USD 3,440.00 · p. 1",
    }
    assert app.dataframe[3].value["Product"].tolist() == [f"{STAND} · p. 1", f"{MONITOR} · p. 1"]
    assert len(app.expander) == 3
    assert any("Review the extracted prices" in message.value for message in app.info)
    assert summary["price_comparison_allowed"] is True
    assert [row["calculated_total"] for row in summary["quotes"]] == ["3980.00", "4060.00", "4000.00"]
    assert summary["quotes"][2]["line_items"][0] == {
        "description": STAND, "quantity": "20", "unit_price": "20.00", "calculated_subtotal": "400.00",
    }


@pytest.mark.parametrize(("quoted_total", "warning"), [
    ("3981", "calculated total differs"),
    ("unknown", "quoted total could not be parsed"),
])
def test_invalid_quoted_total_disables_price_marker(monkeypatch, sample_quotes, quoted_total, warning):
    sample_quotes[0].quoted_total.value = quoted_total
    app, _, summary = analyze_samples(monkeypatch, sample_quotes)
    assert app.metric[0].value == "USD 3,980.00"
    assert all(not metric.delta for metric in app.metric)
    assert any(warning in message.value for message in app.warning)
    assert summary["price_comparison_allowed"] is False


def test_missing_price_is_visible_and_disables_ranking(monkeypatch, sample_quotes):
    sample_quotes[0].line_items[1].unit_price.value = None
    app, _, summary = analyze_samples(monkeypatch, sample_quotes)
    assert app.metric[0].value == "Cannot calculate"
    assert all(not metric.delta for metric in app.metric)
    assert app.dataframe[1].value.iloc[1]["Unit price"] == "Not specified"
    assert app.dataframe[1].value.iloc[1]["Calculated subtotal"] == "Cannot calculate"
    assert summary["price_comparison_allowed"] is False
    assert summary["quotes"][0]["calculated_total"] is None
    assert summary["quotes"][0]["line_items"][1]["calculated_subtotal"] is None


def test_missing_key_shows_setup(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    app = AppTest.from_file(APP, default_timeout=15).run()
    assert not app.exception
    assert any("GOOGLE_API_KEY" in warning.value for warning in app.warning)
