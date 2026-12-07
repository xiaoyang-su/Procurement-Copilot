import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from google import genai
from google.genai import types
from streamlit.testing.v1 import AppTest

from evaluation.run import DIRECTORY, load_answers, reference_quote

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


def start_app(monkeypatch, quotes, tool_response=None):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    extraction_inputs = []
    summary_inputs = []

    def generate_content(*, contents, config, **kwargs):
        if config.response_schema is not None:
            extraction_inputs.append(contents)
            index = (len(extraction_inputs) - 1) % len(quotes)
            return SimpleNamespace(text=quotes[index].model_dump_json())
        if config.tools is not None:
            return tool_response(contents, config)
        summary_inputs.append(json.loads(contents))
        return SimpleNamespace(text="Review the extracted prices and terms.")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(genai, "Client", lambda **kwargs: client)
    app = AppTest.from_file(APP, default_timeout=15).run()
    return app, extraction_inputs, summary_inputs


def analyze_samples(monkeypatch, quotes, *, all_summary_inputs=False, tool_response=None, documents=None):
    app, extraction_inputs, summary_inputs = start_app(monkeypatch, quotes, tool_response)
    if documents is None:
        app.button[0].click().run()
    else:
        app.session_state["sample_documents"] = documents
        app.run()
    app.button[1].click().run()
    assert not app.exception
    assert not app.error
    assert len(extraction_inputs) == len(quotes)
    assert len(summary_inputs) == 1
    return app, extraction_inputs, summary_inputs if all_summary_inputs else summary_inputs[0]


def price_ranks(app):
    return [block.value.splitlines()[0].strip() for block in app.markdown if block.value.startswith("Price rank:")]


def test_sample_workflow_with_simulated_gemini(monkeypatch, sample_quotes):
    app, extraction_inputs, summary = analyze_samples(monkeypatch, sample_quotes)
    assert [line for row in app.text if row.value.startswith("📄") for line in row.value.splitlines()] == [
        "📄 bluepeak.pdf", "📄 cedar.pdf", "📄 northstar.pdf",
    ]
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
    assert app.metric[0].label == "BluePeak Business Tech"
    assert price_ranks(app) == [
        "Price rank: 1 of 3 · **Lowest calculated total**", "Price rank: 3 of 3", "Price rank: 2 of 3",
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
    assert app.title[0].value == "Compare supplier quotations"
    assert [section.value for section in app.subheader] == [
        "Ask about the quotations", "AI procurement summary", "Quotation details", "Source PDFs",
    ]
    assert [section.label for section in app.expander] == [
        "Procurement requirements (optional)",
        "Quotation lookup modes",
        "Quotation terms",
        *(f"Line items · {quote.supplier.value} ({name})" for quote, name in zip(
            sample_quotes, ("bluepeak.pdf", "cedar.pdf", "northstar.pdf"),
        )),
        "bluepeak.pdf", "cedar.pdf", "northstar.pdf",
    ]
    assert all(not section.proto.expanded for section in app.expander)
    assert any("Review the extracted prices" in message.value for message in app.info)
    assert summary["price_comparison_allowed"] is True
    assert [row["calculated_total"] for row in summary["quotes"]] == ["3980.00", "4060.00", "4000.00"]
    assert summary["quotes"][2]["line_items"][0] == {
        "description": STAND, "quantity": "20", "unit_price": "20.00", "calculated_subtotal": "400.00",
    }


def save_sample_requirements(app):
    named(app.text_input, "Product 1").set_value(MONITOR)
    named(app.text_input, "Quantity 1").set_value("20")
    named(app.button, "Add product").click().run()
    assert named(app.text_input, "Product 1").value == MONITOR
    named(app.text_input, "Product 2").set_value(STAND)
    named(app.text_input, "Quantity 2").set_value("20")
    named(app.text_input, "Currency code").set_value(" usd ")
    named(app.text_input, "Maximum budget (optional)").set_value("4,100")
    named(app.text_input, "Maximum delivery time (optional)").set_value("7")
    named(app.selectbox, "Delivery unit").select("Business days")
    named(app.text_input, "Minimum warranty (optional)").set_value("2")
    named(app.selectbox, "Warranty unit").select("Years")
    named(app.button, "Save requirements").click().run()


def test_demo_decision_updates_without_changing_price_rank(monkeypatch, sample_quotes):
    app, extraction_inputs, summary_inputs = start_app(monkeypatch, sample_quotes)
    save_sample_requirements(app)

    assert not app.exception and not app.error
    assert not extraction_inputs and not summary_inputs
    saved = app.session_state["procurement_requirements"]
    assert [(p.description, p.quantity) for p in saved.products] == [(MONITOR, 20), (STAND, 20)]
    assert saved.currency == "USD"
    assert saved.max_budget == Decimal("4100")
    assert saved.max_delivery.model_dump() == {"days": 7, "unit": "business_days"}
    assert saved.minimum_warranty_months == 24
    assert any("Minimum warranty: 24 months" in line.value for line in app.text)

    named(app.button, "Load Sample Quotations").click().run()
    named(app.button, "Analyze Quotations").click().run()
    assert app.session_state["procurement_requirements"] == saved
    assert [metric.value for metric in app.metric] == ["USD 3,980.00", "USD 4,060.00", "USD 4,000.00"]
    assert price_ranks(app)[0].startswith("Price rank: 1 of 3")
    assert len(extraction_inputs) == 3 and len(summary_inputs) == 1
    assert app.success[0].value == "Recommended offer"
    assert "Cedar Workplace Systems (cedar.pdf) · USD 4,060.00" in [row.value for row in app.text]
    matrix = app.dataframe[0].value
    assert matrix.loc["Delivery", "1. BluePeak Business Tech"].startswith("FAIL")
    assert matrix.loc["Warranty", "3. Northstar Office Supply"].startswith("FAIL")
    assert matrix.loc["Requirements eligibility"].tolist() == ["FAIL", "PASS", "FAIL"]
    assert "delivery · 7 business days · cedar.pdf · p. 1 · AI extraction · PDF excerpt verified" in [
        row.value for row in app.text
    ]
    assert "Delivery: 7 business days" in [row.value for row in app.text]

    named(app.text_input, "Maximum budget (optional)").set_value("unknown")
    named(app.button, "Save requirements").click().run()
    assert app.error
    assert app.session_state["procurement_requirements"] == saved
    assert "Cedar Workplace Systems (cedar.pdf) · USD 4,060.00" in [row.value for row in app.text]

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Delivery").set_value("7 business days")
    named(app.button, "Save corrections").click().run()
    assert app.session_state["result"]["corrections"][0].quote.delivery.value == "7 business days"
    assert app.session_state["procurement_requirements"] == saved
    assert "BluePeak Business Tech (bluepeak.pdf) · USD 3,980.00" in [row.value for row in app.text]
    assert "delivery · 7 business days · bluepeak.pdf · Buyer correction · PDF excerpt unavailable" in [
        row.value for row in app.text
    ]
    assert app.session_state["result"]["summary_stale"]

    named(app.text_input, "Maximum delivery time (optional)").set_value("0")
    named(app.selectbox, "Delivery unit").select("Calendar days")
    named(app.text_input, "Maximum budget (optional)").set_value("0")
    named(app.text_input, "Minimum warranty (optional)").set_value("0")
    named(app.button, "Save requirements").click().run()
    edited = app.session_state["procurement_requirements"]
    assert edited.max_delivery.model_dump() == {"days": 0, "unit": "calendar_days"}
    assert edited.max_budget == Decimal(0) and edited.minimum_warranty_months == 0
    assert any("Maximum delivery time: 0 calendar days" in line.value for line in app.text)
    assert "No eligible offer" in [warning.value for warning in app.warning]

    named(app.button, "Clear requirements").click().run()
    assert "procurement_requirements" not in app.session_state
    assert named(app.text_input, "Product 1").value == ""
    assert named(app.selectbox, "Delivery unit").value is None
    assert not any(widget.label == "Product 2" for widget in app.text_input)
    assert price_ranks(app)[0].startswith("Price rank: 1 of 3")
    assert "Initial Procurement Decision" not in [section.value for section in app.subheader]
    assert len(extraction_inputs) == 3 and len(summary_inputs) == 1


@pytest.mark.parametrize("conflict", [False, True])
def test_delivery_investigation_runs_on_click_and_handles_new_evidence(monkeypatch, sample_quotes, conflict):
    agent_requests = []

    def tool_response(contents, config):
        agent_requests.append(contents)
        request = json.loads(contents[0].parts[0].text)

        def call(name, **args):
            return types.Part.from_function_call(name=name, args=args)

        if len(contents) == 1:
            blue = next(row for row in request["current_quotations"] if row["supplier"] == "BluePeak Business Tech")
            assert request["target_quote_ids"] == [blue["quote_id"]]
            return types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[call(
                    "search_document", quote_id=blue["quote_id"], query="expedit rush express",
                )]), finish_reason="STOP",
            )])
        tool_result = contents[-1].parts[0].function_response.response
        if "hits" in tool_result:
            return types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[call(
                    "reextract_field", quote_id=tool_result["quote_id"], field="delivery",
                    hit_ids=[hit["hit_id"] for hit in tool_result["hits"]],
                )]), finish_reason="STOP",
            )])
        assert tool_result["status"] == ("conflicting_terms" if conflict else "verified")
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=[types.Part(text=
                '{"outcome":"answered","result_ids":["r1"]}')]), finish_reason="STOP",
        )])

    documents = []
    for path in sorted((Path(__file__).resolve().parent.parent / "data" / "samples").glob("*.pdf")):
        document = pymupdf.open(stream=path.read_bytes(), filetype="pdf")
        document.new_page()
        if path.name == "bluepeak.pdf":
            page = document.new_page()
            page.insert_text((50, 60), "Expedited delivery for the entire order is 5 business days with no additional charge "
                             "for orders containing at least 20 units of 24-inch Full HD office monitor.", fontsize=7)
            if conflict:
                document.new_page().insert_text((50, 60), "Expedited shipping costs USD 150.")
        documents.append((path.name, document.tobytes()))
        document.close()

    app, _, _ = start_app(monkeypatch, sample_quotes, tool_response=tool_response)
    app.session_state["sample_documents"] = documents
    app.run()
    named(app.button, "Analyze Quotations").click().run()
    save_sample_requirements(app)
    headings = [section.value for section in app.subheader]
    assert headings.index("Initial Procurement Decision") < headings.index("Agentic Investigation") < headings.index(
        "Revised Procurement Decision")
    assert not agent_requests
    assert "delivery_investigation" not in app.session_state["result"]
    named(app.button, "Run Investigation").click().run()

    assert not app.exception
    investigation = app.session_state["result"]["delivery_investigation"][1]
    assert [entry.tool for entry in investigation.answer.trace] == ["search_document", "reextract_field"]
    if conflict:
        assert investigation.outcome == "conflict" and investigation.revised is None
        assert any("Needs Review" in row.value for row in app.warning)
        assert any("Page 4 · Expedited shipping costs" in row.value for row in app.text)
    else:
        assert investigation.outcome == "new_evidence"
        assert investigation.revised.offers[investigation.revised.selected[0]].supplier == "BluePeak Business Tech"
        assert any("Difference from initial recommendation · USD 80.00" == row.value for row in app.text)
        assert "BluePeak Business Tech (bluepeak.pdf) · USD 3,980.00" in [row.value for row in app.text]
    assert any("Cedar Workplace Systems (cedar.pdf) · USD 4,060.00" == row.value for row in app.text)
    assert app.session_state["result"]["originals"][0][2].delivery.value == "10 business days"
    assert not app.session_state["result"]["corrections"]
    assert len(agent_requests) == 3

    app.run()
    assert len(agent_requests) == 3

    named(app.text_input, "Maximum delivery time (optional)").set_value("15")
    named(app.button, "Save requirements").click().run()
    assert "delivery_investigation" not in app.session_state["result"]
    assert all(section.label != "Investigation trace" for section in app.expander)

    named(app.text_input, "Maximum delivery time (optional)").set_value("7")
    named(app.button, "Save requirements").click().run()
    assert len(agent_requests) == 3
    named(app.button, "Run Investigation").click().run()
    assert len(agent_requests) == 6

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Delivery").set_value("7 business days")
    named(app.button, "Save corrections").click().run()
    assert "delivery_investigation" not in app.session_state["result"]


def test_delivery_investigation_retries_failure_and_retains_initial_without_evidence(monkeypatch, sample_quotes):
    requests = []

    def tool_response(contents, config):
        requests.append(contents)
        if len(requests) == 1:
            raise httpx.ReadTimeout("Mock timeout")
        if len(contents) == 1:
            quote_id, = json.loads(contents[0].parts[0].text)["target_quote_ids"]
            part = types.Part.from_function_call(name="search_document", args={
                "quote_id": quote_id, "query": "expedit rush express",
            })
        else:
            assert contents[-1].parts[0].function_response.response["status"] == "no_matches"
            part = types.Part(text='{"outcome":"partial","result_ids":["r1"]}')
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=[part]), finish_reason="STOP",
        )])

    app, _, _ = analyze_samples(monkeypatch, sample_quotes, tool_response=tool_response)
    save_sample_requirements(app)
    assert not requests
    named(app.button, "Run Investigation").click().run()
    failed = app.session_state["result"]["delivery_investigation"][1]
    assert failed.outcome == "failed" and failed.answer.status == "timeout"
    assert any("Investigation failed" in row.value for row in app.error)
    named(app.button, "Retry Investigation").click().run()
    assert not app.exception
    investigation = app.session_state["result"]["delivery_investigation"][1]
    assert investigation.outcome == "no_new_evidence" and investigation.revised is None
    assert not any("review" in warning.value.lower() for warning in app.warning)
    assert any("Initial recommendation retained" in row.value for row in app.info)
    assert "Cedar Workplace Systems (cedar.pdf) · USD 4,060.00" in [row.value for row in app.text]
    assert named(app.button, "Investigate")
    assert named(app.toggle, "Edit extracted values")
    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state


def test_decision_recommends_a_cheaper_larger_order_when_price_rank_is_unavailable(monkeypatch, make_quote):
    quotes = [
        make_quote("Supplier A", [(MONITOR, "20", "50.00")], quoted_total="1000.00"),
        make_quote("Supplier B", [(MONITOR, "24", "40.00")], quoted_total="960.00"),
    ]
    documents = []
    for quote in quotes:
        line = quote.line_items[0]
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((48, 48), "\n".join([
                f"Supplier: {quote.supplier.value}",
                "Currency: USD",
                f"Product: {line.description.value}",
                f"Quantity: {line.quantity.value}",
                f"Unit price: {line.unit_price.value}",
                "Shipping: 0.00",
                "Tax: 0.00",
                "Other charges: 0.00",
                f"Total price: {quote.quoted_total.value}",
            ]))
            documents.append((f"{quote.supplier.value}.pdf", pdf.tobytes()))
    app, _, _ = analyze_samples(monkeypatch, quotes, documents=documents)
    named(app.text_input, "Product 1").set_value(MONITOR)
    named(app.text_input, "Quantity 1").set_value("20")
    named(app.text_input, "Currency code").set_value("USD")
    named(app.button, "Save requirements").click().run()

    assert not app.error and not app.exception
    assert not price_ranks(app)
    assert app.success[0].value == "Recommended offer"
    assert "Supplier B (Supplier B.pdf) · USD 960.00" in [row.value for row in app.text]
    assert app.dataframe[0].value.loc[f"Product · {MONITOR} (minimum 20)", "2. Supplier B"] == (
        "PASS · 24 offered. 4 above the requested minimum."
    )


def test_invalid_requirements_keep_draft_and_last_save(monkeypatch, sample_quotes):
    app, _, _ = start_app(monkeypatch, sample_quotes)
    named(app.button, "Save requirements").click().run()
    assert "Enter at least one product and quantity." in [error.value for error in app.error]
    assert "procurement_requirements" not in app.session_state

    named(app.text_input, "Product 1").set_value(MONITOR)
    named(app.text_input, "Quantity 1").set_value("20")
    named(app.text_input, "Currency code").set_value("USD")
    named(app.button, "Add product").click().run()
    named(app.button, "Save requirements").click().run()
    assert not app.error
    saved = app.session_state["procurement_requirements"]
    assert len(saved.products) == 1
    assert saved.max_budget is saved.max_delivery is saved.minimum_warranty_months is None
    assert any("Maximum budget: Not specified" in line.value for line in app.text)

    named(app.text_input, "Product 2").set_value(STAND)
    named(app.text_input, "Maximum delivery time (optional)").set_value("3")
    named(app.text_input, "Minimum warranty (optional)").set_value("1.5")
    named(app.button, "Save requirements").click().run()
    assert not app.exception
    assert {error.value for error in app.error} == {
        "Enter a number without units or currency symbols.",
        "Select business days or calendar days.",
        "Select months or years.",
        "Enter a non-negative whole number.",
    }
    assert named(app.text_input, "Product 2").value == STAND
    assert named(app.text_input, "Minimum warranty (optional)").value == "1.5"
    assert app.session_state["procurement_requirements"] == saved

    named(app.text_input, "Product 1").set_value("")
    named(app.text_input, "Quantity 1").set_value("")
    named(app.text_input, "Quantity 2").set_value("10.5")
    named(app.text_input, "Maximum delivery time (optional)").set_value("")
    named(app.text_input, "Minimum warranty (optional)").set_value("6")
    named(app.selectbox, "Warranty unit").select("Months")
    named(app.button, "Save requirements").click().run()
    assert not app.error
    edited = app.session_state["procurement_requirements"]
    assert [(p.description, p.quantity) for p in edited.products] == [(STAND, Decimal("10.5"))]
    assert edited.minimum_warranty_months == 6


@pytest.mark.skipif(not hasattr(AppTest, "file_uploader"), reason="AppTest upload controls are unavailable")
def test_upload_counts_and_switching_between_samples_and_uploads(monkeypatch, sample_quotes):
    app, extraction_inputs, summary_inputs = start_app(monkeypatch, [sample_quotes[0], sample_quotes[2]])
    samples_dir = APP.parent / "data" / "samples"
    uploads = [(name, (samples_dir / name).read_bytes(), "application/pdf")
               for name in ("bluepeak.pdf", "northstar.pdf")]
    assert named(app.button, "Analyze Quotations").proto.disabled
    named(app.button, "Load Sample Quotations").click().run()
    assert "Selected PDFs: 3" in [caption.value for caption in app.caption]
    extra_uploads = [(name, uploads[0][1], "application/pdf") for name in ("extra-1.pdf", "extra-2.pdf")]
    for selected in (uploads[:1], uploads + extra_uploads):
        app.file_uploader[0].set_value(selected).run()
        assert named(app.button, "Analyze Quotations").proto.disabled
        assert "sample_documents" not in app.session_state
        assert f"Selected PDFs: {len(selected)}" in [caption.value for caption in app.caption]
        assert not extraction_inputs

    app.file_uploader[0].set_value(uploads).run()
    named(app.button, "Analyze Quotations").click().run()
    assert not app.exception
    assert not app.error
    assert [metric.value for metric in app.metric] == ["USD 3,980.00", "USD 4,000.00"]
    assert price_ranks(app) == [
        "Price rank: 1 of 2 · **Lowest calculated total**", "Price rank: 2 of 2",
    ]
    assert len(extraction_inputs) == 2
    assert summary_inputs[0]["price_comparison_allowed"] is True
    assert list(app.dataframe[0].value.columns) == ["1. BluePeak Business Tech", "2. Northstar Office Supply"]

    named(app.text_input, "Product 1").set_value(MONITOR)
    named(app.text_input, "Quantity 1").set_value("20")
    named(app.text_input, "Currency code").set_value("USD")
    named(app.button, "Save requirements").click().run()
    saved = app.session_state["procurement_requirements"]
    assert len(extraction_inputs) == 2 and len(summary_inputs) == 1

    app.file_uploader[0].clear().run()
    assert "result" not in app.session_state
    assert "sample_documents" not in app.session_state
    assert app.session_state["procurement_requirements"] == saved
    assert "Selected PDFs: 0" in [caption.value for caption in app.caption]
    assert named(app.button, "Analyze Quotations").proto.disabled

    app.file_uploader[0].set_value(uploads).run()
    named(app.button, "Analyze Quotations").click().run()
    assert app.metric
    named(app.button, "Load Sample Quotations").click().run()
    assert not app.file_uploader[0].value
    assert "result" not in app.session_state
    assert app.session_state["procurement_requirements"] == saved
    assert "Selected PDFs: 3" in [caption.value for caption in app.caption]


@pytest.mark.parametrize(("quoted_total", "detail"), [
    ("3981", "Calculated total differs from the supplier's quoted total."),
    ("unknown", "Could not be parsed."),
])
def test_invalid_quoted_total_disables_price_marker(monkeypatch, sample_quotes, quoted_total, detail):
    sample_quotes[0].quoted_total.value = quoted_total
    app, _, summary = analyze_samples(monkeypatch, sample_quotes)
    assert app.metric[0].value == "USD 3,980.00"
    assert not price_ranks(app)
    assert [row.value for row in named(app.expander, "Ranking details").text] == [
        f"BluePeak Business Tech (bluepeak.pdf) · Quoted total · {detail}",
    ]
    assert summary["price_comparison_allowed"] is False


def test_missing_price_is_visible_and_disables_ranking(monkeypatch, sample_quotes):
    sample_quotes[0].line_items[1].unit_price.value = None
    app, _, summary = analyze_samples(monkeypatch, sample_quotes)
    assert app.metric[0].value == "Cannot calculate"
    assert not price_ranks(app)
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


def test_unified_investigation_answers_compound_question_and_clears_stale_results(monkeypatch, sample_quotes):
    model_calls = []

    def tool_response(contents, config):
        request = json.loads(contents[0].parts[0].text)
        model_calls.append(request)

        def call(name, args):
            return types.Part.from_function_call(name=name, args=args)

        if len(contents) == 1:
            parts = [call("get_comparison_result", {"intent": "lowest"})]
        elif len(contents) == 3:
            lowest = contents[-1].parts[0].function_response.response
            cheapest = lowest["ranked_groups"][0][0]["quote_id"]
            parts = [call("get_quote_evidence", {"quote_id": cheapest, "field": "delivery"}),
                     call("get_requirements_result", {"view": "offer", "quote_id": cheapest}),
                     call("get_requirements_result", {"view": "decision"})]
        else:
            parts = [types.Part(text='{"outcome":"answered","result_ids":["r1","r2","r3","r4"]}')]
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=parts), finish_reason="STOP",
        )])

    app, _, _ = analyze_samples(monkeypatch, sample_quotes, tool_response=tool_response)
    question = "Which is cheapest, does its delivery qualify, where is the proof, and which offer is recommended?"

    def ask(value):
        named(app.text_input, "Ask about prices, requirements, or evidence").set_value(value)
        named(app.button, "Investigate").click().run()
        assert not app.exception and not app.error

    def assert_cleared():
        assert "investigation" not in app.session_state["result"]
        assert all(section.label != "Investigation trace" for section in app.expander), [
            (section.label, section.proto.expanded) for section in app.expander
        ]

    ask(" ")
    assert not model_calls
    assert_cleared()
    ask(question)
    assert len(model_calls) == 3 and not model_calls[-1]["requirements_saved"]
    assert any("Save procurement requirements to investigate" in message.value for message in app.info)

    save_sample_requirements(app)
    assert_cleared()
    ask(question)
    assert len(model_calls) == 6 and model_calls[-1]["requirements_saved"]
    assert app.session_state["result"]["investigation"][1].status == "answered"
    text = [element.value for element in app.text]
    assert "Lowest calculated total · USD 3,980.00 · BluePeak Business Tech" in text
    assert any(row.startswith("Delivery · FAIL") and "10 business days" in row for row in text)
    assert "bluepeak.pdf · Page 1" in text
    assert any("Delivery: 10 business days" in element.value for element in named(app.expander, "View PDF excerpt").text)
    assert "Cedar Workplace Systems (cedar.pdf) · USD 4,060.00" in text
    trace = named(app.expander, "Investigation trace").dataframe[0].value
    assert trace["Turn"].tolist() == [1, 2, 2, 2]
    assert trace["Result"].tolist() == ["ok", "verified", "ok", "ok"]

    named(app.text_input, "Maximum budget (optional)").set_value("4100.00")
    named(app.button, "Save requirements").click().run()
    assert "investigation" in app.session_state["result"]
    named(app.text_input, "Maximum budget (optional)").set_value("invalid")
    named(app.button, "Save requirements").click().run()
    assert app.error
    assert "investigation" in app.session_state["result"]
    named(app.text_input, "Maximum budget (optional)").set_value("4050")
    named(app.button, "Save requirements").click().run()
    assert_cleared()

    ask(question)
    named(app.button, "Clear requirements").click().run()
    assert_cleared()
    ask(question)
    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Delivery").set_value("7 business days")
    named(app.button, "Save corrections").click().run()
    assert_cleared()
    ask(question)
    assert any("7 business days (human correction)" in element.value for element in app.text)

    named(app.button, "Analyze Quotations").click().run()
    assert_cleared()
    ask(question)
    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state
    assert all(section.label != "Investigation trace" for section in app.expander)


def test_correct_missing_shipping_and_refresh_summary(monkeypatch, sample_quotes):
    sample_quotes[0].shipping.value = None
    app, inputs, summary_calls = analyze_samples(monkeypatch, sample_quotes, all_summary_inputs=True)
    assert app.metric[0].value == "Cannot calculate"
    assert "Shipping cost: 40.00" in inputs[0]
    assert "Missing field · BluePeak Business Tech (bluepeak.pdf) · Shipping · Not specified." in [
        row.value for row in app.text
    ]
    assert not named(app.expander, "Ranking details").proto.expanded
    assert not summary_calls[0]["price_comparison_allowed"]
    assert not price_ranks(app)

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
    assert not price_ranks(app)
    assert any(row.value.startswith("Quoted total mismatch · BluePeak") for row in app.text)
    named(app.text_input, "Shipping").set_value("40.00")
    named(app.text_input, "Shipping source page").set_value("1")
    named(app.button, "Save corrections").click().run()
    assert not app.exception
    assert not app.error
    assert not any("Price ranking is unavailable" in warning.value for warning in app.warning)
    assert app.metric[0].value == "USD 3,980.00"
    assert price_ranks(app)[0] == "Price rank: 1 of 3 · **Lowest calculated total**"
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
    assert price_ranks(app)[0] == "Price rank: 1 of 3 · **Lowest calculated total**"
    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state
    assert not app.metric


def test_replaces_line_item_and_drops_unconfirmed_source_page(monkeypatch, sample_quotes):
    sample_quotes[0].line_items[1].description.value = "Wrong stand"
    app, _, _ = analyze_samples(monkeypatch, sample_quotes)
    assert not price_ranks(app)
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
    assert price_ranks(app)[0] == "Price rank: 1 of 3 · **Lowest calculated total**"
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


def test_switching_question_modes_updates_the_example_before_submission(monkeypatch, sample_quotes):
    app, _, _ = analyze_samples(monkeypatch, sample_quotes)
    label = "What would you like to know about the quotations?"
    mode = named(app.radio, "Question mode")

    assert named(app.text_input, label).proto.placeholder == "Which page lists BluePeak's shipping charge?"
    mode.set_value("Explain prices").run()
    assert named(app.text_input, label).proto.placeholder == "Why does Northstar cost more than BluePeak?"
    named(app.radio, "Question mode").set_value("Find evidence").run()
    assert named(app.text_input, label).proto.placeholder == "Which page lists BluePeak's shipping charge?"

    assert not app.exception
    assert "evidence_answer" not in app.session_state["result"]
    assert "comparison_answer" not in app.session_state["result"]


def test_evidence_workflow_with_simulated_gemini(monkeypatch, sample_quotes):
    selections = {
        "How much does BluePeak charge for shipping?": (0, "shipping", None),
        "Which page lists Northstar's shipping charge?": (2, "shipping", None),
        "Where is Cedar's unit price for the monitor stand listed?": (1, "unit_price", 1),
    }
    saved_quote_id = None
    calls = []
    grouped_question = "Show the sources for BluePeak's shipping and tax."

    def evidence_response(contents, config):
        nonlocal saved_quote_id
        assert len(contents) == 1
        request = json.loads(contents[0].parts[0].text)
        question = request["question"]
        calls.append(question)
        if question == "Which page lists the shipping charge?":
            parts = [types.Part(text="Which supplier are you asking about?")]
        else:
            if question == "Look up the previous quotation.":
                arguments = [{"quote_id": saved_quote_id, "field": "shipping"}]
            elif question == grouped_question:
                quote_id = request["current_quotations"][0]["quote_id"]
                shipping = {"quote_id": quote_id, "field": "shipping"}
                arguments = [shipping, shipping, {"quote_id": quote_id, "field": "tax"},
                             {"quote_id": "invalid", "field": "shipping"}]
            else:
                quote_index, field, line_index = selections[question]
                quote = request["current_quotations"][quote_index]
                args = {"quote_id": quote["quote_id"], "field": field}
                if line_index is not None:
                    args["line_id"] = quote["lines"][line_index]["line_id"]
                if saved_quote_id is None:
                    saved_quote_id = args["quote_id"]
                arguments = [args]
            parts = [types.Part.from_function_call(name="get_quote_evidence", args=args) for args in arguments]
            parts.append(types.Part(text="I checked the current quotation."))
        return types.GenerateContentResponse(candidates=[
            types.Candidate(content=types.Content(role="model", parts=parts)),
        ])

    app, _, _ = analyze_samples(monkeypatch, sample_quotes, tool_response=evidence_response)
    assert any(title.value == "Ask about the quotations" for title in app.subheader)

    def ask(question):
        count = len(calls)
        named(app.text_input, "What would you like to know about the quotations?").set_value(question)
        named(app.button, "Ask").click().run()
        assert not app.exception
        assert not app.error
        assert len(calls) == count + bool(question.strip())
        answer = app.session_state["result"].get("evidence_answer")
        return answer.results if answer else []

    assert named(app.radio, "Question mode").value == "Find evidence"
    ask("   ")
    assert any("Enter a question" in message.value for message in app.info)

    expected = [
        ("bluepeak.pdf", "USD 40.00", "Shipping cost: 40.00"),
        ("northstar.pdf", "USD 300.00", "Shipping cost: 300.00"),
        ("cedar.pdf", "USD 24.00", f"Product: {STAND}\nQuantity: 20\nUnit price: 24.00"),
    ]
    for question, (filename, amount, excerpt) in zip(selections, expected):
        result, = ask(question)
        assert result["status"] == "verified"
        assert result["excerpt"] == excerpt
        displayed = [element.value for element in app.text]
        assert "I checked the current quotation." not in displayed
        assert f"{filename} · Page 1" in displayed
        details = named(app.expander, "View PDF excerpt")
        assert not details.proto.expanded
        assert [text.value for text in details.text] == [excerpt]
        assert any(amount in text for text in displayed)

    results = ask(grouped_question)
    assert [result["status"] for result in results] == ["verified", "verified", "invalid_arguments"]
    displayed = [element.value for element in app.text]
    assert displayed.count("bluepeak.pdf · Page 1") == 1
    assert "BluePeak Business Tech\nShipping · USD 40.00\nTax · USD 0.00" in displayed
    assert any("Some evidence selections" in warning.value for warning in app.warning)

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Shipping").set_value("41.00")
    named(app.button, "Save corrections").click().run()
    assert "evidence_answer" not in app.session_state["result"]
    result, = ask("How much does BluePeak charge for shipping?")
    assert (result["value"], result["origin"], result["page"], result["excerpt"]) == (
        "41.00", "corrected", None, None,
    )
    assert any("41.00 (human correction) · No matching PDF excerpt" in line.value for line in app.text)
    assert not any(line.value == "Shipping cost: 40.00" for line in app.text)

    named(app.text_input, "Shipping source page").set_value("1")
    named(app.button, "Save corrections").click().run()
    result, = ask("How much does BluePeak charge for shipping?")
    assert result["status"] == "evidence_not_found"
    assert any("bluepeak.pdf, page 1 needs review" in line.value for line in app.text)
    assert not ask("Which page lists the shipping charge?")
    assert any("Name the supplier or filename" in message.value for message in app.info)

    named(app.button, "Load Sample Quotations").click().run()
    assert "result" not in app.session_state
    assert not any(button.label == "Ask" for button in app.button)
    other_pdfs = sorted((APP.parent / "evaluation" / "pdfs").glob("*.pdf"))[:3]
    app.session_state["sample_documents"] = [(path.name, path.read_bytes()) for path in other_pdfs]
    named(app.button, "Analyze Quotations").click().run()
    assert [name for name, _, _ in app.session_state["result"]["originals"]] == [path.name for path in other_pdfs]
    assert ask("Look up the previous quotation.") == [{"status": "invalid_arguments"}]
    assert any("Some evidence selections" in warning.value for warning in app.warning)


@pytest.fixture
def comparison_session(monkeypatch, sample_quotes):
    tool_results = []
    previous_ids = []
    calls = []

    def respond(contents, config):
        assert len(contents) == 1
        declaration, = config.tools[0].function_declarations
        assert declaration.name == "get_comparison_result"
        request = json.loads(contents[0].parts[0].text)
        question = request["question"]
        ids = [entry["quote_id"] for entry in request["current_quotations"]]
        calls.append(question)

        assert declaration.parameters.properties["quote_ids"].items.enum == ids
        requests = {
            "Why does North cost more that blue": {"intent": "difference_drivers", "quote_ids": [ids[2], ids[0]]},
            "Is tax different?": {"intent": "charge", "charge": "tax", "quote_ids": [ids[2], ids[0]]},
            "Explain BluePeak's total.": {"intent": "breakdown", "quote_ids": [ids[0]]},
            "What is BluePeak's total?": {"intent": "totals", "quote_ids": [ids[0]]},
            "What is the price ranking?": {"intent": "ranking"},
            "Why is ranking unavailable?": {"intent": "blockers"},
        }
        if question == "Use the previous quote ID.":
            requests[question] = {"intent": "totals", "quote_ids": [previous_ids[-1]]}
        if question == "Gemini is unavailable.":
            raise ValueError("simulated service failure")
        previous_ids.append(ids[0])
        part = (types.Part(text="Which supplier?") if question == "Why does it cost more?"
                else types.Part.from_function_call(name=declaration.name, args=requests[question]))
        return types.GenerateContentResponse(candidates=[
            types.Candidate(content=types.Content(role="model", parts=[part])),
        ])

    def start(quotes=None, documents=None):
        app, inputs, _ = analyze_samples(
            monkeypatch, sample_quotes if quotes is None else quotes, tool_response=respond, documents=documents,
        )

        def ask(question):
            count = len(calls)
            named(app.radio, "Question mode").set_value("Explain prices")
            named(app.text_input, "What would you like to know about the quotations?").set_value(question)
            named(app.button, "Ask").click().run()
            assert not app.exception
            assert not app.error
            assert len(calls) == count + 1
            answer = app.session_state["result"].get("comparison_answer")
            if answer:
                tool_results.extend(answer.results)

        return app, inputs, ask, tool_results

    return start


def test_explains_sample_price_difference_and_ranking(comparison_session):
    app, inputs, ask, results = comparison_session()
    assert [metric.value for metric in app.metric] == ["USD 3,980.00", "USD 4,060.00", "USD 4,000.00"]
    assert all(f"Total price: {total}.00" in content for content, total in zip(inputs, [3980, 4060, 4000]))
    overview_tables = len(app.dataframe)
    ask("Why does North cost more that blue")
    facts = results[-1]
    assert facts["ranking_available"]
    assert facts["blockers"] == []
    assert [group[0]["file_name"] for group in facts["ranked_groups"]] == [
        "bluepeak.pdf", "northstar.pdf", "cedar.pdf",
    ]
    northstar, bluepeak = facts["breakdowns"]
    assert [(q["calculated_total"], q["quoted_total"]["amount"]) for q in (northstar, bluepeak)] == [
        ("4000.00", "4000.00"), ("3980.00", "3980.00"),
    ]
    assert facts["difference"]["line_items"] == [
        {"description": STAND, "subtotal_difference": "-100.00"},
        {"description": MONITOR, "subtotal_difference": "-140.00"},
    ]
    assert facts["difference"]["charges"] == {"shipping": "260.00", "tax": "0.00", "other_charges": "0.00"}
    assert facts["difference"]["total_difference"] == "20.00"
    assert len(app.dataframe) == overview_tables
    details = named(app.expander, "View cost details")
    assert not details.proto.expanded
    assert app.table[-1].value.loc[MONITOR].to_dict() == {
        "Selected quote": "USD 3,300.00", "Reference quote": "USD 3,440.00", "Difference": "−USD 140.00",
    }
    displayed = {element.value for element in app.text}
    assert {
        "Northstar Office Supply costs USD 20.00 more than BluePeak Business Tech (USD 4,000.00 vs. USD 3,980.00).",
        "Line-item costs are USD 240.00 lower and shipping is USD 260.00 higher.",
    } <= displayed
    assert not any(line.startswith("Rank ") or "Same amount" in line for line in displayed)

    ask("What is BluePeak's total?")
    assert "BluePeak Business Tech · Calculated total · USD 3,980.00" in [element.value for element in app.text]
    assert not app.table
    ask("Is tax different?")
    assert "Northstar Office Supply and BluePeak Business Tech both list USD 0.00 for tax." in [
        element.value for element in app.text
    ]
    assert not app.table

    ask("Use the previous quote ID.")
    assert results[-1] == {"status": "invalid_arguments"}
    assert any("Some price selections" in warning.value for warning in app.warning)
    ask("Why does it cost more?")
    assert any("Name the quotations" in message.value for message in app.info)
    ask("Gemini is unavailable.")
    assert any("comparison lookup failed" in warning.value for warning in app.warning)
    assert len(app.metric) == 3


def test_explanation_uses_current_ranking_and_saved_corrections(comparison_session, sample_quotes):
    sample_quotes[0].shipping.value = None
    app, _, ask, results = comparison_session()
    ask("Explain BluePeak's total.")
    facts = results[-1]
    assert not facts["ranking_available"]
    assert facts["ranked_groups"] is None
    assert [blocker["reason"] for blocker in facts["blockers"]] == ["missing"]
    quote = facts["breakdowns"][0]
    assert quote["charges"]["shipping"] == {"amount": None, "value": None, "page": None}
    assert quote["charges"]["tax"]["amount"] == "0.00"
    displayed = {element.value for element in app.text}
    assert {"Shipping · Not specified", "Tax · USD 0.00 · p. 1",
            "BluePeak Business Tech · Calculated total · Cannot calculate"} <= displayed
    assert "Price ranking is unavailable." not in displayed
    assert "Missing field · BluePeak Business Tech (bluepeak.pdf) · Shipping · Not specified." in displayed
    assert not price_ranks(app)

    named(app.toggle, "Edit extracted values").set_value(True).run()
    named(app.text_input, "Shipping").set_value("41.00")
    named(app.button, "Save corrections").click().run()
    assert "comparison_answer" not in app.session_state["result"]
    ask("Explain BluePeak's total.")
    assert results[-1]["breakdowns"][0]["calculated_total"] == "3981.00"
    assert results[-1]["breakdowns"][0]["quoted_total_status"] == "mismatch"
    assert results[-1]["blockers"][0]["field"] == "quoted_total"
    assert any("Does not match the calculated total" in element.value for element in app.text)

    named(app.text_input, "Shipping").set_value("40.00")
    named(app.button, "Save corrections").click().run()
    ask("Explain BluePeak's total.")
    assert results[-1]["ranking_available"]
    assert results[-1]["breakdowns"][0]["charges"]["shipping"]["amount"] == "40.00"
    assert results[-1]["breakdowns"][0]["calculated_total"] == "3980.00"
    assert price_ranks(app)[0] == "Price rank: 1 of 3 · **Lowest calculated total**"


def test_explanation_displays_tied_price_ranks(comparison_session, sample_quotes):
    sample_quotes[2].shipping.value = "280.00"
    sample_quotes[2].quoted_total.value = "3980.00"
    app, _, ask, results = comparison_session()
    ask("What is the price ranking?")
    assert [len(group) for group in results[-1]["ranked_groups"]] == [2, 1]
    assert price_ranks(app) == [
        "Price rank: 1 of 3 (tie) · **Tied for lowest calculated total**",
        "Price rank: 3 of 3",
        "Price rank: 1 of 3 (tie) · **Tied for lowest calculated total**",
    ]
    assert any(text.value.startswith("Rank 1 (tie) · BluePeak") and "Northstar" in text.value for text in app.text)
    assert "Rank 3 · Cedar Workplace Systems (cedar.pdf)" in [text.value for text in app.text]


@pytest.mark.parametrize("oak_monitor_quantity", ["10", "10.00"])
def test_groups_elm_oak_and_ash_blockers_with_expandable_fields(comparison_session, oak_monitor_quantity):
    filenames = ["h-elm.pdf", "i-oak.pdf", "j-ash.pdf"]
    documents = [(name, (DIRECTORY / "pdfs" / name).read_bytes()) for name in filenames]
    labels = load_answers()["documents"]
    quotes = [reference_quote(labels[name]) for name in filenames]
    quotes[1].line_items[0].quantity.value = oak_monitor_quantity
    app, inputs, ask, results = comparison_session(quotes, documents)
    assert all(quote.supplier.value in text for quote, text in zip(quotes, inputs))
    assert [metric.value for metric in app.metric] == ["EUR 1,500.00", "USD 1,555.00", "USD 1,426.00"]
    ask("Why is ranking unavailable?")

    assert not results[-1]["ranking_available"]
    assert not price_ranks(app)
    reasons = [
        "Currency mismatch · Elm Trade Supplies — EUR · Oak Workplace Gear, Ash Office Products — USD",
        "Product mismatch · Elm Trade Supplies, Ash Office Products — Adjustable Stand S10 · Oak Workplace Gear — Fixed Stand S12",
        "Quantity mismatch — Display M24 · Elm Trade Supplies, Oak Workplace Gear — 10 · Ash Office Products — 9",
        "Quantity mismatch — Adjustable Stand S10 · Elm Trade Supplies — 10 · Ash Office Products — 11",
    ]
    displayed = [row.value for row in app.text]
    assert "\n".join(reasons[:3]) in displayed
    assert "\n".join(reasons) in displayed
    affected = named(app.expander, "Affected fields")
    assert not affected.proto.expanded
    assert len(affected.text) == len(results[-1]["blockers"]) == 11
    assert any("Ash Office Products (j-ash.pdf) · Line 1 quantity (9 × Display M24)" in entry.value
               for entry in affected.text)
    assert any("Product absent from Oak Workplace Gear (i-oak.pdf)." in entry.value for entry in affected.text)


def test_lists_separate_missing_invalid_and_conflicting_amounts(comparison_session, sample_quotes):
    sample_quotes[0].shipping.value = None
    sample_quotes[1].tax.value = "unknown"
    sample_quotes[2].quoted_total.value = "4500.00"
    app, _, ask, _ = comparison_session()
    ask("Why is ranking unavailable?")
    reasons = "\n".join((
        "Missing field · BluePeak Business Tech (bluepeak.pdf) · Shipping · Not specified.",
        "Invalid amount · Cedar Workplace Systems (cedar.pdf) · Tax · Could not be parsed.",
        "Quoted total mismatch · Northstar Office Supply (northstar.pdf) · Quoted total · Calculated total differs from the supplier's quoted total.",
    ))
    assert [row.value for row in app.text].count(reasons) == 2
    assert all(expander.label != "Affected fields" for expander in app.expander)
