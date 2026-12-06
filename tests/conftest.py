import dotenv
import httpx
import pytest

from procurement_copilot.models import ExtractedField, LineItem, Quotation


@pytest.fixture(autouse=True)
def block_real_http(monkeypatch):
    def reject_request(*args, **kwargs):
        pytest.fail("Tests must mock Gemini requests.")

    monkeypatch.setattr(httpx.Client, "send", reject_request)
    monkeypatch.setattr(httpx.AsyncClient, "send", reject_request)


@pytest.fixture(autouse=True)
def ignore_local_dotenv(monkeypatch):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


@pytest.fixture
def make_quote():
    def field(value):
        return ExtractedField(value=value, page=1 if value is not None else None)

    def make(supplier="Acme", items=None, **overrides):
        if items is None:
            items = [("24-inch Full HD office monitor", "20", "10.00")]
        values = {
            "supplier": supplier,
            "currency": "USD",
            "shipping": "0.00",
            "tax": "0.00",
            "other_charges": "0.00",
            "quoted_total": "200.00",
            "delivery": "5 business days",
            "warranty": "12 months",
            "payment_terms": "Net 30",
            "validity": "December 31, 2026",
        } | overrides
        return Quotation(
            **{key: field(value) for key, value in values.items()},
            line_items=[
                LineItem(description=field(description), quantity=field(quantity), unit_price=field(price))
                for description, quantity, price in items
            ],
        )

    return make
