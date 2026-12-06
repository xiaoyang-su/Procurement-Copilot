import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from google import genai
from google.genai import types
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app.py"
MONITOR = "24-inch Full HD office monitor"
STAND = "Adjustable desktop monitor stand"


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


def analyze_samples(monkeypatch, quotes, *, all_summary_inputs=False, evidence_response=None):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    extraction_inputs = []
    summary_inputs = []

    def generate_content(*, contents, config, **kwargs):
        if config.response_schema is not None:
            extraction_inputs.append(contents)
            index = (len(extraction_inputs) - 1) % len(quotes)
            return SimpleNamespace(text=quotes[index].model_dump_json())
        if config.tools is not None:
            return evidence_response(contents, config)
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
    return app, extraction_inputs, summary_inputs if all_summary_inputs else summary_inputs[0]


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
    assert [caption.value for caption in app.caption if caption.value.startswith("Price rank:")] == [
        "Price rank: 1 of 3", "Price rank: 3 of 3", "Price rank: 2 of 3",
    ]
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


def named(elements, label):
    return next(element for element in elements if element.label == label)


def test_correct_missing_shipping_and_refresh_summary(monkeypatch, sample_quotes):
    sample_quotes[0].shipping.value = None
    app, inputs, summary_calls = analyze_samples(monkeypatch, sample_quotes, all_summary_inputs=True)
    assert app.metric[0].value == "Cannot calculate"
    assert "Shipping cost: 40.00" in inputs[0]
    assert any("Shipping · Not specified" in warning.value for warning in app.warning)
    assert not summary_calls[0]["price_comparison_allowed"]
    assert all(not metric.delta for metric in app.metric)

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Shipping").set_value("-40")
    named(app.text_input, "Shipping source page").set_value("2")
    named(app.text_input, "Line 1 Quantity").set_value("ten")
    named(app.text_input, "Warranty").set_value("30 months")
    named(app.button, "Save corrections").click().run()
    assert [error.value.split(":")[0] for error in app.error] == ["Shipping", "Line 1 Quantity"]
    assert "page number that exists" in app.error[0].value
    assert named(app.text_input, "Shipping").value == "-40"
    assert named(app.text_input, "Shipping source page").value == "2"
    assert "36 months" in app.dataframe[0].value.loc["Warranty", "1. BluePeak Business Tech"]
    assert app.metric[0].value == "Cannot calculate"
    assert not app.session_state["result"]["corrections"]

    named(app.text_input, "Shipping").set_value("41.00")
    named(app.text_input, "Shipping source page").set_value("1")
    named(app.text_input, "Line 1 Quantity").set_value("20")
    named(app.text_input, "Warranty").set_value("36 months")
    named(app.button, "Save corrections").click().run()
    assert app.metric[0].value == "USD 3,981.00"
    assert not app.metric[0].delta
    assert any("calculated total differs" in warning.value for warning in app.warning)
    named(app.text_input, "Shipping").set_value("40.00")
    named(app.text_input, "Shipping source page").set_value("1")
    named(app.button, "Save corrections").click().run()
    assert not app.exception
    assert not app.error
    assert not any("Shipping · Not specified" in warning.value or "Price ranking is disabled" in warning.value
                   or "calculated total differs" in warning.value
                   for warning in app.warning)
    assert app.metric[0].value == "USD 3,980.00"
    assert app.metric[0].delta == "Lowest calculated total"
    assert app.dataframe[0].value.loc["Shipping", "1. BluePeak Business Tech"] == "40.00 · p. 1 · Corrected"
    assert any("summary is out of date" in warning.value for warning in app.warning)
    assert any(expander.label == "Original AI extraction" for expander in app.expander)
    assert len(summary_calls) == 1
    assert app.session_state["result"]["originals"][0][2].shipping.value is None

    named(app.button, "Generate summary from current values").click().run()
    assert summary_calls[-1]["price_comparison_allowed"]
    assert summary_calls[-1]["quotes"][0]["shipping"] == "40.00"
    assert summary_calls[-1]["quotes"][0]["calculated_total"] == "3980.00"
    assert not any("summary is out of date" in warning.value for warning in app.warning)
    named(app.checkbox, "I confirmed these quotes are for comparable products and quantities.").uncheck().run()
    assert not app.metric[0].delta
    assert app.metric[0].value == "USD 3,980.00"
    assert any("summary is out of date" in warning.value for warning in app.warning)
    named(app.checkbox, "I confirmed these quotes are for comparable products and quantities.").check().run()
    assert app.metric[0].delta == "Lowest calculated total"
    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state
    assert not app.metric
    assert not app.session_state["buyer_confirmed"]


def test_replaces_line_item_and_drops_unconfirmed_source_page(monkeypatch, sample_quotes):
    sample_quotes[0].line_items[1].description.value = "Wrong stand"
    app, _, _ = analyze_samples(monkeypatch, sample_quotes)
    assert not app.metric[0].delta
    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Delivery").set_value("12 business days")
    named(app.checkbox, "Remove line 2").check()
    named(app.button, "Add line item").click().run()
    assert named(app.text_input, "Delivery").value == "12 business days"
    assert named(app.checkbox, "Remove line 2").value
    named(app.text_input, "Line 3 Product").set_value(STAND)
    named(app.text_input, "Line 3 Quantity").set_value("20")
    named(app.text_input, "Line 3 Unit price").set_value("25.00")
    named(app.text_input, "Line 3 Unit price source page").set_value("1")
    named(app.text_input, "Tax").set_value("0")
    named(app.button, "Save corrections").click().run()
    assert not app.exception
    assert not app.error
    assert app.metric[0].delta == "Lowest calculated total"
    assert app.dataframe[0].value.loc["Delivery", "1. BluePeak Business Tech"] == "12 business days · Corrected"
    assert app.dataframe[0].value.loc["Tax", "1. BluePeak Business Tech"] == "0 · Corrected"
    assert app.dataframe[1].value.iloc[1].to_dict() == {
        "Product": f"{STAND} · Corrected",
        "Quantity": "20 · Corrected",
        "Unit price": "25.00 · p. 1 · Corrected",
        "Calculated subtotal": "USD 500.00 · p. 1",
    }
    original = app.session_state["result"]["originals"][0][2]
    assert original.line_items[1].description.value == "Wrong stand"
    assert original.delivery.page == 1
    named(app.text_input, "Tax").set_value("  ")
    named(app.button, "Save corrections").click().run()
    assert app.dataframe[0].value.loc["Tax", "1. BluePeak Business Tech"] == "Not specified · Corrected"
    assert app.metric[0].value == "Cannot calculate"


def test_evidence_workflow_with_simulated_gemini(monkeypatch, sample_quotes):
    selections = {
        "How much does BluePeak charge for shipping?": (0, "shipping", None),
        "Which page lists Northstar's shipping charge?": (2, "shipping", None),
        "Where is Cedar's unit price for the monitor stand listed?": (1, "unit_price", 1),
    }
    tool_results = []
    saved_quote_id = None

    def reply(part):
        return types.GenerateContentResponse(candidates=[
            types.Candidate(content=types.Content(role="model", parts=[part])),
        ])

    def evidence_response(contents, config):
        nonlocal saved_quote_id
        request = json.loads(contents[0].parts[0].text)
        question = request["question"]
        if len(contents) == 1:
            if question == "Which page lists the shipping charge?":
                return reply(types.Part(text="Which supplier are you asking about?"))
            if question == "Look up the previous quotation.":
                args = {"quote_id": saved_quote_id, "field": "shipping"}
            else:
                quote_index, field, line_index = selections[question]
                quote = request["current_quotations"][quote_index]
                args = {"quote_id": quote["quote_id"], "field": field}
                if line_index is not None:
                    args["line_id"] = quote["lines"][line_index]["line_id"]
                if saved_quote_id is None:
                    saved_quote_id = args["quote_id"]
            return reply(types.Part.from_function_call(name="get_quote_evidence", args=args))

        assert len(contents) == 3
        assert contents[1].role == "model"
        assert contents[1].parts[0].function_call.name == "get_quote_evidence"
        response = contents[2].parts[0].function_response
        assert response.name == "get_quote_evidence"
        tool_results.append(response.response)
        return reply(types.Part(text="I checked the current quotation."))

    app, _, _ = analyze_samples(monkeypatch, sample_quotes, evidence_response=evidence_response)
    assert any(title.value == "Ask about quote evidence" for title in app.subheader)

    def ask(question):
        named(app.text_input, "Which quoted value would you like to verify?").set_value(question)
        named(app.button, "Find evidence").click().run()
        assert not app.exception
        assert not app.error

    expected = [
        ("bluepeak.pdf", "USD 40.00", "Shipping cost: 40.00"),
        ("northstar.pdf", "USD 300.00", "Shipping cost: 300.00"),
        ("cedar.pdf", "USD 24.00", f"Product: {STAND}\nQuantity: 20\nUnit price: 24.00"),
    ]
    for question, (filename, amount, excerpt) in zip(selections, expected):
        ask(question)
        assert tool_results[-1]["status"] == "verified"
        assert tool_results[-1]["excerpt"] == excerpt
        displayed = [element.value for element in app.text]
        assert "I checked the current quotation." in displayed
        assert f"{filename} · Page 1" in displayed
        assert excerpt in displayed
        assert any(amount in text and "AI extraction" in text for text in displayed)

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Shipping").set_value("41.00")
    named(app.button, "Save corrections").click().run()
    assert "evidence_answer" not in app.session_state["result"]
    ask("How much does BluePeak charge for shipping?")
    result = tool_results[-1]
    assert (result["value"], result["origin"], result["page"], result["excerpt"]) == (
        "41.00", "corrected", None, None,
    )
    assert any("USD 41.00 · Human correction" in line.value for line in app.text)
    assert any("No PDF excerpt supports the current value" in warning.value for warning in app.warning)
    assert not any(line.value == "Shipping cost: 40.00" for line in app.text)

    named(app.text_input, "Shipping source page").set_value("1")
    named(app.button, "Save corrections").click().run()
    ask("How much does BluePeak charge for shipping?")
    assert tool_results[-1]["status"] == "evidence_not_found"
    assert any(line.value == "bluepeak.pdf · Page 1 (needs review)" for line in app.text)
    ask("Which page lists the shipping charge?")
    assert len(tool_results) == 5
    assert any("The evidence tool was not called" in message.value for message in app.info)

    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state
    assert not any(button.label == "Find evidence" for button in app.button)
    other_pdfs = sorted((APP.parent / "evaluation" / "pdfs").glob("*.pdf"))[:3]
    app.session_state["documents"] = [(path.name, path.read_bytes()) for path in other_pdfs]
    named(app.button, "Analyze Quotations").click().run()
    assert [name for name, _, _ in app.session_state["result"]["originals"]] == [path.name for path in other_pdfs]
    ask("Look up the previous quotation.")
    assert tool_results[-1] == {"status": "invalid_arguments"}
    assert any("The evidence tool call failed" in warning.value for warning in app.warning)
