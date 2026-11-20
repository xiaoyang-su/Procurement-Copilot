from pathlib import Path

import llm
from models import ExtractedField, Quotation
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app.py"


def quote(supplier, unit, shipping, total, delivery, warranty):
    values = dict(supplier=supplier, product="24-inch Full HD office monitor", quantity="20",
                  currency="USD", unit_price=unit, shipping=shipping, tax="0.00", other_charges="0.00",
                  quoted_total=total, delivery=delivery, warranty=warranty, payment_terms="Net 30", validity=None)
    return Quotation(**{key: ExtractedField(value=value, page=1 if value else None) for key, value in values.items()})


def test_sample_workflow_with_simulated_llm(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    quotes = iter([
        quote("BluePeak", "172", "40", "3480", "10 business days", "36 months"),
        quote("Cedar", "179", "0", "3580", "7 business days", "24 months"),
        quote("Northstar", "165", "300", "3600", "5 business days", "12 months"),
    ])
    monkeypatch.setattr(llm, "extract_quote", lambda client, pages: next(quotes))
    monkeypatch.setattr(llm, "summarize", lambda client, rows, eligible: "BluePeak has the lowest total; review terms.")
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.button[0].click().run()
    app.checkbox[0].check().run()
    app.button[1].click().run()
    assert not app.exception
    assert [metric.value for metric in app.metric] == ["USD 3,480.00", "USD 3,580.00", "USD 3,600.00"]
    assert app.metric[0].delta == "Lowest calculated total"
    assert len(app.dataframe) == 1
    assert len(app.expander) == 3
    assert any("BluePeak has the lowest total" in message.value for message in app.info)


def test_missing_key_shows_setup(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    app = AppTest.from_file(APP, default_timeout=15).run()
    assert not app.exception
    assert any("GOOGLE_API_KEY" in warning.value for warning in app.warning)
