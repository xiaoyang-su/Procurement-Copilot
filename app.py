"""Local Streamlit prototype for comparing text-based PDF quotes."""
import os
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
import httpx
from pydantic import ValidationError
from procurement_copilot.comparison import (
    MAX_QUOTATIONS, MIN_QUOTATIONS, calculated_total, comparison_eligible,
    comparison_scope_matches, line_subtotal, money, number, product_key, show, summary_rows,
    supported_quote_count, term_leaders,
)
from procurement_copilot.comparison_lookup import ComparisonLookup
from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.llm import ask_comparison, ask_quote_evidence, extract_quote, summarize
from procurement_copilot.pdf_parser import PDFExtractionError, extract_pdf_text
from procurement_copilot.quote_editor import LINE_LABELS, QUOTE_LABELS, edit_quote, show_with_page


MODEL_ERRORS = (genai_errors.APIError, httpx.RequestError, ValidationError, ValueError)
SUMMARY_ERRORS = (*MODEL_ERRORS, KeyError)
SELECT_QUOTATIONS = f"Select {MIN_QUOTATIONS} or {MAX_QUOTATIONS} text-based PDF quotations."


def clear_result():
    st.session_state.pop("result", None)
    st.session_state.pop("evidence_question", None)
    st.session_state.pop("question_mode", None)
    st.session_state.pop("correction_notice", None)
    st.session_state.pop("edit_quotes", None)
    for key in list(st.session_state):
        if key.startswith("correction_"):
            del st.session_state[key]


def uploaded_documents_changed():
    st.session_state.pop("sample_documents", None)
    clear_result()


def create_client():
    return genai.Client(vertexai=True, api_key=os.environ["GOOGLE_API_KEY"])


def update_summary(result, items, eligible):
    try:
        with st.spinner("Generating the AI summary…"):
            result["summary"] = summarize(
                create_client(), summary_rows([(name, q) for name, _, q in items]), eligible,
            )
        result["summary_stale"] = False
    except SUMMARY_ERRORS as exc:
        st.error(f"Summary failed ({type(exc).__name__}). Check model access and try again.")


def show_quote_question(result, items, reviewed, comparison):
    st.subheader("Ask about the quotations")
    mode = st.radio("Question mode", ("Find evidence", "Explain prices"),
                    horizontal=True, key="question_mode")
    st.caption(
        "**Find evidence** locates a quoted value in the source PDF and shows the page and excerpt when available.  \n"
        "**Explain prices** breaks down totals and price differences or shows what prevents a ranking."
    )
    example = (
        "Why does Northstar cost more than BluePeak?" if mode == "Explain prices"
        else "Which page lists BluePeak's shipping charge?"
    )
    with st.form("quote_question"):
        question = st.text_input(
            "What would you like to know about the quotations?", key="evidence_question",
            placeholder=example,
        )
        submitted = st.form_submit_button("Ask")

    if submitted:
        result.pop("evidence_answer", None)
        result.pop("comparison_answer", None)
        if not question.strip():
            st.info("Enter a question about the quotations.")
        elif mode == "Explain prices":
            try:
                with st.spinner("Checking totals and price ranking…"):
                    result["comparison_answer"] = ask_comparison(create_client(), comparison, question.strip())
            except (*MODEL_ERRORS, KeyError):
                st.warning("The comparison lookup failed. Check your Gemini connection and try again.")
        else:
            lookup = QuoteEvidence([(name, pages, review) for (name, pages, _), review in zip(items, reviewed)])
            try:
                with st.spinner("Looking up quote evidence…"):
                    result["evidence_answer"] = ask_quote_evidence(create_client(), lookup, question.strip())
            except (*MODEL_ERRORS, KeyError):
                st.error("The evidence lookup failed. Check your Gemini connection and try again.")

    if answer := result.get("comparison_answer"):
        show_comparison_answer(answer)
    elif answer := result.get("evidence_answer"):
        show_evidence_answer(answer)


def show_evidence_answer(answer):
    if answer.status == "not_called":
        st.info(
            "Name the supplier or filename and the field you want to verify. "
            "Include the product or line number for an item-specific value."
        )
        return
    if answer.status == "failed":
        st.warning("Gemini could not select the requested evidence. Please try again.")
        return

    if any(record["status"] == "invalid_arguments" for record in answer.results):
        st.warning("Some evidence selections could not be used. Check the supplier, field, and product.")
    verified = defaultdict(list)
    for record in answer.results:
        status = record["status"]
        if status == "invalid_arguments":
            continue
        if status == "verified":
            key = (record.get("quote_id", record["file_name"]), record["page"])
            verified[key].append(record)
            continue
        supplier = record["supplier"] or record["file_name"]
        reference = record["file_name"]
        if record["page"] is not None:
            reference += f", page {record['page']} needs review"
        note = "" if status == "missing_value" else " · No matching PDF excerpt"
        st.text(f"{supplier} · {evidence_value(record)}{note} · {reference}")

    for records in verified.values():
        first = records[0]
        supplier = first["supplier"] or first["file_name"]
        values = [evidence_value(record) for record in records]
        st.text(" · ".join((supplier, values[0])) if len(values) == 1 else "\n".join([supplier, *values]))
        st.text(f"{first['file_name']} · Page {first['page']}")
        excerpts = list(dict.fromkeys(record["excerpt"] for record in records))
        with st.expander("View PDF excerpts" if len(excerpts) > 1 else "View PDF excerpt"):
            st.text("\n\n".join(excerpts))


def evidence_value(record):
    label = (QUOTE_LABELS | LINE_LABELS)[record["field"]]
    value = record["value"] or "Not specified"
    if record["value"] is not None and record["currency"]:
        value = money(number(value), record["currency"])
    if record["line_number"] is not None:
        parts = [f"Line {record['line_number']}", record["product"], label]
        label = " · ".join(part for part in parts if part)
    if record["origin"] == "corrected":
        value += " (human correction)"
    return f"{label} · {value}"


def quote_name(record):
    supplier = record["supplier"]
    return f"{supplier} ({record['file_name']})" if supplier and supplier.strip() else record["file_name"]


def field_label(path):
    line, separator, key = path.partition(".")
    if separator:
        index = line.removeprefix("line_items[").removesuffix("]")
        return f"Line {index} {LINE_LABELS[key].lower()}"
    return QUOTE_LABELS.get(path, "Product line items")


def comparison_blocker_text(blocker):
    messages = {
        "quote_count": SELECT_QUOTATIONS,
        "missing": "Not specified.",
        "invalid": "Could not be parsed.",
        "nonpositive_quantity": "Quantity must be greater than zero for ranking.",
        "duplicate_product": "Product appears more than once in this quotation.",
        "currency_mismatch": "Currency differs across quotations.",
        "product_mismatch": "This product is absent from another quotation's product list.",
        "quantity_mismatch": "Quantity for this product differs across quotations.",
        "mismatch": "Calculated total differs from the supplier's quoted total.",
    }
    message = messages[blocker["reason"]]
    if blocker["quote"] is None:
        return message
    if blocker.get("missing_quotes"):
        missing = ", ".join(quote_name(quote) for quote in blocker["missing_quotes"])
        message = f"Product absent from {missing}."
    field = field_label(blocker["field"])
    detail = f" ({blocker['detail']})" if blocker["detail"] is not None else ""
    return f"{quote_name(blocker['quote'])} · {field}{detail} · {message}"


def group_blockers(blockers, key):
    groups = defaultdict(list)
    for blocker in blockers:
        groups[key(blocker)].append(blocker)
    return groups


def grouped_blocker_details(groups, quote_labels, value_field):
    details = []
    for matches in groups.values():
        suppliers = ", ".join(quote_labels[blocker["quote"]["quote_id"]] for blocker in matches)
        value = matches[0][value_field].strip()
        details.append(f"{suppliers} — {value}")
    return " · ".join(details)


def show_comparison_blockers(blockers, *, compact=False):
    reason_labels = {
        "quote_count": "Quotation count",
        "currency_mismatch": "Currency mismatch",
        "product_mismatch": "Product mismatch",
        "quantity_mismatch": "Quantity mismatch",
        "missing": "Missing field",
        "invalid": "Invalid amount",
        "nonpositive_quantity": "Quantity must be positive",
        "duplicate_product": "Duplicate product",
        "mismatch": "Quoted total mismatch",
    }
    grouped = defaultdict(list)
    rows = []
    for blocker in blockers:
        reason = blocker["reason"]
        if reason == "currency_mismatch" or (
            reason in {"product_mismatch", "quantity_mismatch"} and "product" in blocker
        ):
            grouped[reason].append(blocker)
        else:
            rows.append({"Reason": reason_labels[reason], "Details": comparison_blocker_text(blocker)})

    quotes = {
        blocker["quote"]["quote_id"]: blocker["quote"]
        for matches in grouped.values()
        for blocker in matches
    }
    names = {quote_id: (quote["supplier"] or "").strip() for quote_id, quote in quotes.items()}
    counts = Counter(name.casefold() for name in names.values())
    labels = {
        quote_id: name if name and counts[name.casefold()] == 1 else quote_name(quotes[quote_id])
        for quote_id, name in names.items()
    }

    if currencies := grouped.get("currency_mismatch"):
        by_currency = group_blockers(currencies, lambda blocker: blocker["detail"])
        rows.append({"Reason": reason_labels["currency_mismatch"],
                     "Details": grouped_blocker_details(by_currency, labels, "detail")})
    if products := grouped.get("product_mismatch"):
        by_product = group_blockers(products, lambda blocker: product_key(blocker["product"]))
        rows.append({"Reason": reason_labels["product_mismatch"],
                     "Details": grouped_blocker_details(by_product, labels, "product")})
    by_product = group_blockers(grouped.get("quantity_mismatch", []), lambda blocker: product_key(blocker["product"]))
    for matches in by_product.values():
        product = matches[0]["product"].strip()
        by_quantity = group_blockers(matches, lambda blocker: Decimal(blocker["quantity"]))
        rows.append({"Reason": f"{reason_labels['quantity_mismatch']} — {product}",
                     "Details": grouped_blocker_details(by_quantity, labels, "quantity")})

    if compact:
        st.text("\n".join(f"{row['Reason']} · {row['Details']}" for row in rows))
    else:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    if grouped:
        with st.expander("Affected fields"):
            for matches in grouped.values():
                for blocker in matches:
                    st.text(comparison_blocker_text(blocker))


def amount_display(record, currency=None):
    if record["value"] is None:
        return "Not specified"
    if record["amount"] is None:
        value = f"{record['value']} (invalid amount)"
    else:
        value = money(Decimal(record["amount"]), currency) if currency else record["value"]
    return value + (f" · p. {record['page']}" if record["page"] else "")


def calculated_amount_display(amount, currency):
    return money(Decimal(amount) if amount is not None else None, currency)


def product_display(line):
    description = (line["description"] or "").strip()
    if not description:
        return "Not specified"
    return description + (f" · p. {line['description_page']}" if line["description_page"] else "")


def show_cost_breakdown(record):
    currency = record["currency"]
    if record["line_items"]:
        st.table(pd.DataFrame([
            {
                "Line": line["line_number"],
                "Product": product_display(line),
                "Quantity": amount_display(line["quantity"]),
                "Unit price": amount_display(line["unit_price"], currency),
                "Calculated subtotal": calculated_amount_display(line["calculated_subtotal"], currency),
            }
            for line in record["line_items"]
        ]).set_index("Line"))
    else:
        st.text("No product line items.")
    for field, amount in record["charges"].items():
        st.text(f"{QUOTE_LABELS[field]} · {amount_display(amount, currency)}")


def supplier_label(record):
    return (record["supplier"] or "").strip() or record["file_name"]


def show_totals(record):
    kind = record["total_kind"]
    for quote in record["breakdowns"]:
        currency = quote["currency"]
        if kind == "both" and quote["quoted_total_status"] == "matches":
            amount = amount_display(quote["quoted_total"], currency)
            st.text(f"{quote_name(quote)} · Calculated and supplier quoted total · {amount}")
            continue
        values = []
        if kind != "quoted":
            total = calculated_amount_display(quote["calculated_total"], currency)
            values.append(f"Calculated total · {total}")
        if kind != "calculated":
            values.append(f"Supplier quoted total · {amount_display(quote['quoted_total'], currency)}")
        name = quote_name(quote) if kind != "calculated" else supplier_label(quote)
        st.text(" · ".join([name, *values]))


def show_breakdown_answer(quote):
    currency = quote["currency"]
    total = calculated_amount_display(quote["calculated_total"], currency)
    summary = f"{supplier_label(quote)} · Calculated total · {total}"
    if quote["calculated_total"] is not None:
        items_total = sum((Decimal(line["calculated_subtotal"]) for line in quote["line_items"]), Decimal(0))
        components = [f"{money(items_total, currency)} in line items"]
        components.extend(f"{money(Decimal(amount['amount']), currency)} for {QUOTE_LABELS[field].lower()}"
                          for field, amount in quote["charges"].items() if Decimal(amount["amount"]))
        summary += f" ({' + '.join(components)})"
    st.text(summary)
    quoted_status = quote["quoted_total_status"]
    if quoted_status == "mismatch":
        quoted = amount_display(quote["quoted_total"], currency)
        st.text(f"Supplier quoted total · {quoted} · Does not match the calculated total")
    elif quoted_status == "matches":
        st.text("Matches the supplier's quoted total.")
    else:
        st.text(f"Supplier quoted total · {amount_display(quote['quoted_total'], currency)}")
    with st.expander(f"View cost details for {supplier_label(quote)}"):
        st.text(quote_name(quote))
        show_cost_breakdown(quote)


def show_pair_cost_details(quote, reference, difference):
    currency = difference["currency"]
    reference_lines = {product_key(line["description"]): line for line in reference["line_items"]}
    rows = [
        (item["description"], item["calculated_subtotal"],
         reference_lines[product_key(item["description"])]["calculated_subtotal"], change["subtotal_difference"])
        for item, change in zip(quote["line_items"], difference["line_items"])
    ]
    rows.extend((QUOTE_LABELS[field], quote["charges"][field]["amount"], reference["charges"][field]["amount"], change)
                for field, change in difference["charges"].items())
    with st.expander("View cost details"):
        st.text(f"{quote_name(quote)} relative to {quote_name(reference)}")
        table = []
        for label, amount, baseline, change in rows:
            delta = Decimal(change)
            direction = "+" if delta > 0 else "−" if delta < 0 else ""
            table.append({
                "Cost": label,
                "Selected quote": calculated_amount_display(amount, currency),
                "Reference quote": calculated_amount_display(baseline, currency),
                "Difference": direction + money(abs(delta), currency),
            })
        st.table(pd.DataFrame(table).set_index("Cost"))


def show_difference_answer(record):
    quote, reference = record["breakdowns"]
    difference = record["difference"]
    currency = difference["currency"]
    delta = Decimal(difference["total_difference"])
    name, baseline = supplier_label(quote), supplier_label(reference)
    amount, baseline_amount = (calculated_amount_display(q["calculated_total"], currency) for q in (quote, reference))
    if delta:
        direction = "more" if delta > 0 else "less"
        st.text(f"{name} costs {money(abs(delta), currency)} {direction} than {baseline} "
                f"({amount} vs. {baseline_amount}).")
    else:
        st.text(f"{name} and {baseline} have the same calculated total of {amount}.")
    if record["intent"] == "difference_drivers":
        item_changes = [Decimal(line["subtotal_difference"]) for line in difference["line_items"]]
        items_delta = sum(item_changes, Decimal(0))
        changes = [(items_delta, "line-item costs are")]
        changes.extend((Decimal(value), f"{QUOTE_LABELS[field].lower()} is")
                       for field, value in difference["charges"].items())
        drivers = [f"{label} {money(abs(change), currency)} {'higher' if change > 0 else 'lower'}"
                   for change, label in changes if change]
        if not items_delta and any(item_changes):
            drivers.insert(0, "line-item differences offset each other")
        if drivers:
            message = " and ".join(filter(None, (", ".join(drivers[:-1]), drivers[-1])))
            st.text(f"{message[0].upper()}{message[1:]}.")
        else:
            st.text("Line items and charges match.")
    show_pair_cost_details(quote, reference, difference)


def show_charge_answer(record):
    field = record["charge"]
    quotes = record["breakdowns"]
    if record["difference"] and Decimal(record["difference"]["charges"][field]) == 0:
        first, second = quotes
        amount = calculated_amount_display(first["charges"][field]["amount"], first["currency"])
        st.text(f"{supplier_label(first)} and {supplier_label(second)} both list {amount} "
                f"for {QUOTE_LABELS[field].lower()}.")
        return
    st.text("\n".join(f"{supplier_label(quote)} · {QUOTE_LABELS[field]} · "
                      f"{amount_display(quote['charges'][field], quote['currency'])}" for quote in quotes))
    if record["difference"]:
        delta = Decimal(record["difference"]["charges"][field])
        st.text(f"{supplier_label(quotes[0])} · {money(abs(delta), quotes[0]['currency'])} "
                f"{'higher' if delta > 0 else 'lower'} than {supplier_label(quotes[1])}")


def show_comparison_answer(answer):
    if answer.status == "not_called":
        st.info("Name the quotations and the price or charge you want to compare, or ask about the price ranking.")
        return
    if answer.status == "failed":
        st.warning("Gemini could not select the requested price facts. Please try again.")
        return
    if any(record["status"] != "ok" for record in answer.results):
        st.warning("Some price selections could not be used. Check the suppliers and the price or charge requested.")

    shown_blockers = False
    for record in answer.results:
        if record["status"] != "ok":
            continue
        intent = record.get("intent")
        quotes = record["breakdowns"]
        requires_comparison = intent in {"ranking", "lowest", "blockers", "difference", "difference_drivers"} or (
            intent == "charge" and len(quotes) == 2
        )
        if requires_comparison and not record["ranking_available"]:
            if not shown_blockers:
                st.text("Price ranking is unavailable.")
                show_comparison_blockers(record["blockers"], compact=True)
                shown_blockers = True
        elif intent == "ranking":
            position = 1
            for ties in record["ranked_groups"]:
                names = ", ".join(quote_name(quote) for quote in ties)
                placement = " (tie)" if len(ties) > 1 else ""
                st.text(f"Rank {position}{placement} · {names}")
                position += len(ties)
        elif intent == "lowest":
            names = ", ".join(supplier_label(quote) for quote in quotes)
            amount = calculated_amount_display(quotes[0]["calculated_total"], quotes[0]["currency"])
            label = "Tied for lowest calculated total" if len(quotes) > 1 else "Lowest calculated total"
            st.text(f"{label} · {amount} · {names}")
        elif intent == "blockers":
            st.text("The current quotations meet the price ranking requirements.")
        elif intent == "totals":
            show_totals(record)
        elif intent == "breakdown":
            for quote in quotes:
                show_breakdown_answer(quote)
        elif intent == "charge":
            show_charge_answer(record)
        elif intent in {"difference", "difference_drivers"}:
            show_difference_answer(record)
        else:
            st.info("Submit the question again to see a price answer.")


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
st.write("Compare two or three supplier quotations and review the evidence behind each offer.")

left, right = st.columns([1, 2])
with left:
    st.subheader("1 · Choose quotations")
    if st.button("Load Sample Quotations", use_container_width=True):
        paths = sorted((BASE / "data" / "samples").glob("*.pdf"))
        st.session_state["sample_documents"] = [(p.name, p.read_bytes()) for p in paths]
        st.session_state["upload_version"] = st.session_state.get("upload_version", 0) + 1
        clear_result()
    uploaded = st.file_uploader(
        "Or upload two or three text-based PDFs", type="pdf", accept_multiple_files=True,
        key=f"upload_{st.session_state.get('upload_version', 0)}", on_change=uploaded_documents_changed,
    )
    samples = st.session_state.get("sample_documents", [])
    documents = [(f.name, f.getvalue()) for f in uploaded] if uploaded else samples
    if samples:
        st.caption("Sample quotations")
        for name, _ in samples:
            st.text(f"📄 {name}")
    valid_count = supported_quote_count(len(documents))
    st.caption(f"Selected PDFs: {len(documents)}")
    if not valid_count:
        st.info(SELECT_QUOTATIONS)
    analyze = st.button("Analyze Quotations", type="primary", use_container_width=True, disabled=not valid_count)
    st.caption("Text-based PDFs only. Your document text is sent to Google Vertex AI for analysis.")

with right:
    st.subheader("2 · Review the comparison")
    st.info("Review each source before making a purchase decision. AI can make mistakes.")
    if not os.getenv("GOOGLE_API_KEY"):
        st.warning("Add GOOGLE_API_KEY to a .env file in this project, then restart the app. See README for setup.")

if analyze:
    if not valid_count:
        st.error(SELECT_QUOTATIONS)
    elif not os.getenv("GOOGLE_API_KEY"):
        st.error("A Vertex AI Express Mode API key is required to analyze quotations.")
    else:
        try:
            with st.spinner("Reading quotations and analyzing supplier offers…"):
                client = create_client()
                items = []
                for name, content in documents:
                    pages = extract_pdf_text(content)
                    items.append((name, pages, extract_quote(client, pages)))
            clear_result()
            result = {
                "originals": items, "corrections": {}, "summary": None,
                "summary_stale": False, "editor_version": 0,
            }
            st.session_state["result"] = result
            update_summary(result, items, comparison_eligible([q for _, _, q in items]))
        except PDFExtractionError as exc:
            st.error(f"Could not read a quotation: {exc}")
        except MODEL_ERRORS as exc:
            st.error(f"Analysis failed ({type(exc).__name__}). Check your API key, model access, network, and PDF content; then try again.")

if "result" in st.session_state:
    result = st.session_state["result"]
    reviewed = [
        result["corrections"].get(index, ReviewedQuote(original))
        for index, (_, _, original) in enumerate(result["originals"])
    ]
    items = [
        (name, pages, review.quote)
        for (name, pages, _), review in zip(result["originals"], reviewed)
    ]
    quotes = [q for _, _, q in items]
    totals = [calculated_total(q) for q in quotes]
    comparison = ComparisonLookup([(name, quote) for name, _, quote in items])
    group = comparison.get_comparison_result({})
    eligible = group["ranking_available"]
    st.divider()
    st.caption("SUPPLIER OVERVIEW")
    st.header("Compare the offers")
    if notice := st.session_state.pop("correction_notice", None):
        st.success(notice)
    edit_quote(result)
    positions = {}
    next_position = 1
    for tie in group["ranked_groups"] or []:
        positions.update(dict.fromkeys((entry["quote_id"] for entry in tie), next_position))
        next_position += len(tie)
    columns = st.columns(len(quotes))
    for column, (name, _, q), total, review, entry in zip(columns, items, totals, reviewed, comparison.catalog):
        with column:
            position = positions.get(entry["quote_id"])
            st.metric(show(q.supplier), money(total, q.currency.value),
                      "Lowest calculated total" if position == 1 else None, delta_color="off")
            if position is not None:
                st.caption(f"Price rank: {position} of {len(quotes)}")
            st.caption("  ·  ".join(
                f"{QUOTE_LABELS[key]}: {show_with_page(getattr(q, key), (None, key) in review.corrected)}"
                for key in ("delivery", "warranty")
            ))
            if (None, "supplier") in review.corrected:
                st.caption(f"Supplier: {show_with_page(q.supplier, corrected=True)}")
            st.caption(f"Source: {name}")
    if not eligible:
        st.warning("Price ranking is unavailable. Review the affected quotation fields below.")
        show_comparison_blockers(group["blockers"])
    if comparison_scope_matches(quotes):
        fastest = term_leaders(quotes, "delivery", highest=False)
        longest = term_leaders(quotes, "warranty", highest=True)
        if fastest or longest:
            st.subheader("At a glance")
            if fastest:
                st.write("**Fastest stated delivery:** " + ", ".join(fastest))
            if longest:
                st.write("**Longest stated warranty:** " + ", ".join(longest) + " — compare coverage and conditions in the source.")
    table = []
    for key, label in QUOTE_LABELS.items():
        if key == "supplier":
            continue
        row = {"Field": label}
        for index, review in enumerate(reviewed, 1):
            q = review.quote
            row[f"{index}. {show(q.supplier)}"] = show_with_page(
                getattr(q, key), (None, key) in review.corrected,
            )
        table.append(row)
    st.dataframe(pd.DataFrame(table).set_index("Field"), use_container_width=True)
    st.subheader("Product line items")
    for (name, _, q), review in zip(items, reviewed):
        st.markdown(f"**{show(q.supplier)}**")
        st.caption(f"Source: {name}  ·  Currency: {show_with_page(q.currency, (None, 'currency') in review.corrected)}")
        if not q.line_items:
            st.write("No product line items.")
            continue
        lines = []
        for index, item in enumerate(q.line_items):
            subtotal = line_subtotal(item)
            pages = sorted({field.page for field in (item.quantity, item.unit_price) if field.page is not None})
            subtotal_display = money(subtotal, q.currency.value)
            if subtotal is not None and pages:
                subtotal_display += " · " + ", ".join(f"p. {page}" for page in pages)
            lines.append({
                **{label: show_with_page(getattr(item, key), (index, key) in review.corrected)
                   for key, label in LINE_LABELS.items()},
                "Calculated subtotal": subtotal_display,
            })
        st.dataframe(pd.DataFrame(lines), use_container_width=True, hide_index=True)
    st.caption(
        "Verify extracted values against the indicated PDF pages. Calculated totals add all "
        "product subtotals, shipping, tax, and other charges when each is available."
    )
    show_quote_question(result, items, reviewed, comparison)
    st.subheader("AI procurement summary")
    if result["summary_stale"] or result["summary"] is None:
        if st.button("Generate summary from current values"):
            update_summary(result, items, eligible)
    if result["summary_stale"] and result["summary"]:
        st.warning("AI summary is out of date. Regenerate it to include the current comparison.")
        with st.expander("Previous AI summary"):
            st.write(result["summary"])
    elif result["summary"]:
        st.info(result["summary"])
    st.caption("AI recommendation based on the comparison values. Review assumptions and terms.")
    if result["corrections"]:
        with st.expander("Original AI extraction"):
            for index in result["corrections"]:
                name, _, original = result["originals"][index]
                st.markdown(f"**{name}**")
                st.json(original.model_dump(), expanded=False)
    st.subheader("Source evidence")
    for name, pages, _ in items:
        with st.expander(name):
            for page in pages:
                st.markdown(f"**Page {page.page_number}**")
                st.text(page.text or "No extractable text on this page.")
