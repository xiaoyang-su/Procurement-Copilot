from io import BytesIO
from pathlib import Path

import pymupdf
import streamlit as st
from streamlit.testing.v1 import AppTest


def test_uploaded_quotation_is_shown_by_page(monkeypatch):
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "Acme quote: 10 chairs, total USD 1,250")
        content = document.tobytes()
    uploaded = BytesIO(content)
    uploaded.name = "quote.pdf"
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: uploaded)

    app = AppTest.from_file(Path(__file__).resolve().parent.parent / "app.py").run()
    assert not app.exception
    assert app.subheader[0].value == "Extracted text: quote.pdf"
    assert app.expander[0].label == "Page 1"
    assert "total USD 1,250" in app.text[0].value
