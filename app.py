"""First slice of the procurement quotation review workflow."""

import streamlit as st

from pdf_parser import PDFExtractionError, extract_pdf_text


st.set_page_config(page_title="Procurement Copilot", page_icon="📄")
st.title("Procurement Copilot")
st.write("Upload a text-based supplier quotation to inspect its contents by page.")
uploaded = st.file_uploader("Supplier quotation PDF", type="pdf")

if uploaded is not None:
    try:
        pages = extract_pdf_text(uploaded.getvalue())
    except PDFExtractionError as exc:
        st.error(str(exc))
    else:
        st.subheader(f"Extracted text: {uploaded.name}")
        for page in pages:
            with st.expander(f"Page {page.page_number}", expanded=True):
                st.text(page.text or "No extractable text on this page.")
        st.caption("Review the original PDF for accuracy. Structured extraction and comparison are not yet available.")
