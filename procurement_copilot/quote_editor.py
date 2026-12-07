"""Streamlit form for reviewing one supplier quotation at a time."""

import streamlit as st

from .comparison import show
from .corrections import ReviewedQuote, validate_draft
from .models import LineItem, Quotation

QUOTE_LABELS = {
    "supplier": "Supplier", "currency": "Currency", "shipping": "Shipping", "tax": "Tax",
    "other_charges": "Other charges", "quoted_total": "Quoted total", "delivery": "Delivery",
    "warranty": "Warranty", "payment_terms": "Payment terms", "validity": "Quote validity",
}
LINE_LABELS = {"description": "Product", "quantity": "Quantity", "unit_price": "Unit price"}


def show_with_page(field, corrected=False):
    reference = f" · p. {field.page}" if field.page else ""
    return show(field) + reference + (" · Corrected" if corrected else "")


def edit_quote(result):
    if not st.toggle("Edit extracted values", key="edit_quotes"):
        return

    originals = result["originals"]
    index = st.selectbox(
        "Quotation to edit", range(len(originals)),
        format_func=lambda i: f"{i + 1}. {originals[i][0]}",
        key="correction_selected",
        help="Save this quotation before selecting a different file.",
    )
    name, pages, original = originals[index]
    reviewed = result["corrections"].get(index, ReviewedQuote(original))
    quote = reviewed.quote
    prefix = f"correction_{result['editor_version']}_{index}"
    added_key = f"{prefix}_added"
    values = {}
    feedback = {}

    def edit_field(key, label, record, line_index=None):
        current = getattr(record, key) if record is not None else None
        row_key = f"{prefix}_{line_index}_{key}"
        left, right = st.columns([3, 1])
        value = left.text_input(label, value=(current.value or "") if current else "", key=row_key)
        page = right.text_input(f"{label} source page", key=f"{row_key}_page")
        if current:
            origin = "Corrected" if (line_index, key) in reviewed.corrected else "AI extraction"
            left.caption(f"Saved ({origin}) · {show_with_page(current)}")
        values[line_index, key] = (value, page)
        feedback[line_index, key] = st.empty()

    with st.form(prefix):
        st.caption(
            f"Editing {name}. Blank values are missing. For a changed value, enter a source page "
            "only after checking the PDF. A blank page leaves an unchanged value's reference as saved."
        )
        for key in Quotation.model_fields:
            if key != "line_items":
                edit_field(key, QUOTE_LABELS[key], quote)

        kept = []
        for line_index in range(len(quote.line_items) + st.session_state.get(added_key, 0)):
            line = quote.line_items[line_index] if line_index < len(quote.line_items) else None
            st.markdown(f"**Line item {line_index + 1}**")
            for key, label in LINE_LABELS.items():
                edit_field(key, f"Line {line_index + 1} {label}", line, line_index)
            if not st.checkbox(f"Remove line {line_index + 1}", key=f"{prefix}_remove_{line_index}"):
                kept.append(line_index)
        save = st.form_submit_button("Save corrections", type="primary")
        add = st.form_submit_button("Add line item")

    if add:
        st.session_state[added_key] = st.session_state.get(added_key, 0) + 1
        st.rerun()
    if not save:
        return
    edited, errors = validate_draft(reviewed, values, kept, {page.page_number for page in pages})
    if errors:
        for (line_index, key), messages in errors.items():
            label = QUOTE_LABELS[key] if line_index is None else f"Line {line_index + 1} {LINE_LABELS[key]}"
            feedback[line_index, key].error(f"{label}: {' '.join(messages)}")
        return
    if edited != reviewed:
        result["corrections"][index] = edited
        result["summary_stale"] = True
        result.pop("evidence_answer", None)
        result.pop("comparison_answer", None)
        result.pop("investigation", None)
    st.session_state.pop(added_key, None)
    result["editor_version"] += 1
    st.session_state["correction_notice"] = f"Saved corrections for {name}."
    st.rerun()
