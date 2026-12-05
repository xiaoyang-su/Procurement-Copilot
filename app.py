"""Local Streamlit prototype for comparing three text-based PDF quotes."""
import os
from pathlib import Path
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
import httpx
from pydantic import ValidationError
from comparison import (
    calculated_total, comparison_eligible, comparison_scope_matches, line_subtotal, money,
    number, show, term_leaders,
)
from llm import extract_quote, summarize
from pdf_parser import PDFExtractionError, extract_pdf_text


def show_with_page(field):
    reference = f" · p. {field.page}" if field.page else ""
    return show(field) + reference


load_dotenv()
BASE = Path(__file__).resolve().parent
st.set_page_config(page_title="Procurement Copilot", page_icon="◈", layout="wide")
st.markdown("""<style>
.stApp {background: #f6f8fc; color: #182338;}
.block-container {max-width: 1200px; padding-top: 2rem;}
h1, h2, h3 {color: #12223b;}
div[data-testid="stMetric"] {background: white; border: 1px solid #e3e9f2; border-radius: 14px; padding: 18px;}
div.stButton > button {border-radius: 9px; font-weight: 600;}
div[data-testid="stExpander"] {background: white; border-radius: 10px;}
</style>""", unsafe_allow_html=True)
st.caption("PROCUREMENT COPILOT  /  QUOTATION INTELLIGENCE")
st.title("Better decisions start with a clearer comparison.")
st.write("Compare three supplier quotations, surface trade-offs, and review the evidence behind each offer.")

left, right = st.columns([1, 2])
with left:
    st.subheader("1 · Choose quotations")
    if st.button("Load Sample Quotations", use_container_width=True):
        paths = sorted((BASE / "data" / "samples").glob("*.pdf"))
        st.session_state["documents"] = [(p.name, p.read_bytes()) for p in paths]
        st.session_state["upload_version"] = st.session_state.get("upload_version", 0) + 1
        st.session_state.pop("result", None)
    def clear_result():
        st.session_state.pop("result", None)
    uploaded = st.file_uploader("Or upload three text-based PDFs", type="pdf", accept_multiple_files=True,
                                key=f"upload_{st.session_state.get('upload_version', 0)}", on_change=clear_result)
    if uploaded:
        documents = [(f.name, f.getvalue()) for f in uploaded]
        st.caption(f"{len(documents)} uploaded file(s) selected")
    else:
        documents = st.session_state.get("documents", [])
        if documents:
            st.caption("Sample quotations selected: " + ", ".join(name for name, _ in documents))
    confirmed = st.checkbox("I confirmed these quotes are for comparable products and quantities.", on_change=clear_result)
    analyze = st.button("Analyze Quotations", type="primary", use_container_width=True)
    st.caption("Text-based PDFs only. Your document text is sent to Google Vertex AI for analysis.")

with right:
    st.subheader("2 · Review the comparison")
    st.info("Review each source before making a purchase decision. AI can make mistakes.")
    if not os.getenv("GOOGLE_API_KEY"):
        st.warning("Add GOOGLE_API_KEY to a .env file in this project, then restart the app. See README for setup.")

if analyze:
    st.session_state.pop("result", None)
    if not os.getenv("GOOGLE_API_KEY"):
        st.error("A Vertex AI Express Mode API key is required to analyze quotations.")
    elif len(documents) != 3:
        st.error("Please select exactly three PDF quotations.")
    else:
        try:
            with st.spinner("Reading quotations and analyzing supplier offers…"):
                client = genai.Client(vertexai=True, api_key=os.environ["GOOGLE_API_KEY"])
                items = []
                for name, content in documents:
                    pages = extract_pdf_text(content)
                    items.append((name, pages, extract_quote(client, pages)))
                quotes = [item[2] for item in items]
                products_comparable = comparison_scope_matches(quotes, confirmed)
                eligible = comparison_eligible(quotes, confirmed)
                totals = [calculated_total(q) for q in quotes]
                rows = []
                for (name, _, q), total in zip(items, totals):
                    row = {field: show(value) for field, value in q if field != "line_items"}
                    row["source_document"] = name
                    row["calculated_total"] = format(total, "f") if total is not None else None
                    row["line_items"] = []
                    for item in q.line_items:
                        subtotal = line_subtotal(item)
                        row["line_items"].append({
                            **{field: show(value) for field, value in item},
                            "calculated_subtotal": format(subtotal, "f") if subtotal is not None else None,
                        })
                    rows.append(row)
                summary = summarize(client, rows, eligible)
                st.session_state["result"] = (items, totals, eligible, products_comparable, summary)
        except PDFExtractionError as exc:
            st.error(f"Could not read a quotation: {exc}")
        except (genai_errors.APIError, httpx.RequestError, ValidationError, ValueError) as exc:
            st.error(f"Analysis failed ({type(exc).__name__}). Check your API key, model access, network, and PDF content; then try again.")

if "result" in st.session_state:
    items, totals, eligible, products_comparable, summary = st.session_state["result"]
    st.divider()
    st.caption("SUPPLIER OVERVIEW")
    st.header("Compare the offers")
    lowest = min(totals) if eligible else None
    for column, (name, _, q), total in zip(st.columns(3), items, totals):
        with column:
            st.metric(show(q.supplier), money(total, q.currency.value), "Lowest calculated total" if lowest is not None and total == lowest else None, delta_color="off")
            st.caption(f"Delivery: {show(q.delivery)}  ·  Warranty: {show(q.warranty)}")
            st.caption(f"Source: {name}")
    if not eligible:
        st.warning(
            "Price ranking is disabled. Buyer confirmation, a shared currency, and matching "
            "products and quantities are required. All totals must be calculable and agree with "
            "the quoted totals where provided."
        )
    for (_, _, q), total in zip(items, totals):
        quoted_value = q.quoted_total.value
        quoted = number(quoted_value)
        if quoted_value and quoted_value.strip() and quoted is None:
            st.warning(f"{show(q.supplier)}: quoted total could not be parsed. Review the source.")
        elif total is not None and quoted is not None and total != quoted:
            st.warning(f"{show(q.supplier)}: calculated total differs from the quoted total. Review the source.")
    if products_comparable:
        quotes = [q for _, _, q in items]
        fastest = term_leaders(quotes, "delivery", highest=False)
        longest = term_leaders(quotes, "warranty", highest=True)
        if fastest or longest:
            st.subheader("At a glance")
            if fastest:
                st.write("**Fastest stated delivery:** " + ", ".join(fastest))
            if longest:
                st.write("**Longest stated warranty:** " + ", ".join(longest) + " — compare coverage and conditions in the source.")
    labels = {"currency": "Currency", "shipping": "Shipping", "tax": "Tax", "other_charges": "Other charges", "quoted_total": "Quoted total", "delivery": "Delivery", "warranty": "Warranty", "payment_terms": "Payment terms", "validity": "Quote validity"}
    table = []
    for key, label in labels.items():
        row = {"Field": label}
        for index, (_, _, q) in enumerate(items, 1):
            row[f"{index}. {show(q.supplier)}"] = show_with_page(getattr(q, key))
        table.append(row)
    st.dataframe(pd.DataFrame(table).set_index("Field"), use_container_width=True)
    st.subheader("Product line items")
    for name, _, q in items:
        st.markdown(f"**{show(q.supplier)}**")
        st.caption(f"Source: {name}  ·  Currency: {show_with_page(q.currency)}")
        if not q.line_items:
            st.write("No product line items extracted.")
            continue
        lines = []
        for item in q.line_items:
            subtotal = line_subtotal(item)
            pages = sorted({field.page for field in (item.quantity, item.unit_price) if field.page is not None})
            subtotal_display = money(subtotal, q.currency.value)
            if subtotal is not None and pages:
                subtotal_display += " · " + ", ".join(f"p. {page}" for page in pages)
            lines.append({
                "Product": show_with_page(item.description),
                "Quantity": show_with_page(item.quantity),
                "Unit price": show_with_page(item.unit_price),
                "Calculated subtotal": subtotal_display,
            })
        st.dataframe(pd.DataFrame(lines), use_container_width=True, hide_index=True)
    st.caption(
        "Verify extracted values against the indicated PDF pages. Calculated totals add all "
        "product subtotals, shipping, tax, and other charges when each is available."
    )
    st.subheader("AI procurement summary")
    st.info(summary)
    st.caption("AI recommendation based on extracted data; assumptions and terms require human review.")
    st.subheader("Source evidence")
    for name, pages, _ in items:
        with st.expander(name):
            for page in pages:
                st.markdown(f"**Page {page.page_number}**")
                st.text(page.text or "No extractable text on this page.")
