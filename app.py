"""Local Streamlit prototype for comparing three text-based PDF quotes."""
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
    calculated_total, comparison_scope_matches, line_subtotal, money,
    price_warnings, product_key, ranking, show, summary_rows, term_leaders,
)
from procurement_copilot.comparison_lookup import ComparisonLookup
from procurement_copilot.corrections import ReviewedQuote
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.llm import ask_comparison, ask_quote_evidence, extract_quote, summarize
from procurement_copilot.pdf_parser import PDFExtractionError, extract_pdf_text
from procurement_copilot.quote_editor import LINE_LABELS, QUOTE_LABELS, edit_quote, show_with_page


MODEL_ERRORS = (genai_errors.APIError, httpx.RequestError, ValidationError, ValueError)
SUMMARY_ERRORS = (*MODEL_ERRORS, KeyError)


def clear_result():
    st.session_state.pop("result", None)
    st.session_state.pop("evidence_question", None)
    st.session_state.pop("correction_notice", None)
    st.session_state.pop("edit_quotes", None)
    for key in list(st.session_state):
        if key.startswith("correction_"):
            del st.session_state[key]


def documents_changed():
    clear_result()
    st.session_state["buyer_confirmed"] = False


def confirmation_changed():
    if "result" in st.session_state:
        result = st.session_state["result"]
        result["summary_stale"] = True
        result.pop("comparison_answer", None)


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


def show_quote_question(result, items, reviewed, confirmed):
    st.subheader("Ask about the quotations")
    with st.form("quote_evidence"):
        question = st.text_input(
            "What would you like to know about the quotations?", key="evidence_question",
            placeholder="Why does Northstar cost more than BluePeak even though its monitor is cheaper?",
        )
        submitted = st.form_submit_button("Find evidence")
        explain = st.form_submit_button("Explain prices")

    if submitted or explain:
        result.pop("evidence_answer", None)
        result.pop("comparison_answer", None)
        if not question.strip():
            st.info("Enter a question about the quotations.")
        elif explain:
            lookup = ComparisonLookup([(name, quote) for name, _, quote in items], confirmed)
            try:
                with st.spinner("Checking totals and price ranking…"):
                    result["comparison_answer"] = ask_comparison(create_client(), lookup, question.strip())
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
            "The evidence tool was not called. Specify the supplier or filename, the field to verify, "
            "and the product or line number if applicable."
        )
        return
    if answer.status == "failed":
        st.warning("Gemini could not complete the answer. " + (
            "The lookup results are shown below." if answer.results else "Please try again."
        ))
    if answer.text and any(record["status"] == "verified" for record in answer.results):
        st.text(answer.text)

    for record in answer.results:
        status = record["status"]
        if status == "invalid_arguments":
            st.warning("The evidence tool call failed. Check the supplier, field, and line item, then try again.")
            continue
        label = (QUOTE_LABELS | LINE_LABELS)[record["field"]]
        origin = "Human correction" if record["origin"] == "corrected" else "AI extraction"
        value = record["value"] or "Not specified"
        if record["value"] is not None and record["currency"]:
            value = f"{record['currency']} {value}"
        subject = record["supplier"] or record["file_name"]
        if record["line_number"] is not None:
            subject += f" · Line {record['line_number']}"
            if record["product"]:
                subject += f" · {record['product']}"
        st.text(f"{subject} · {label} · {value} · {origin}")
        if status == "verified":
            st.text(f"{record['file_name']} · Page {record['page']}")
            st.text(record["excerpt"])
        else:
            reference = record["file_name"]
            if record["page"] is not None:
                reference += f" · Page {record['page']} (needs review)"
            st.text(reference)
            if status == "missing_value":
                st.warning("This field is missing. There is no evidence to verify.")
            else:
                st.warning("No PDF excerpt supports the current value. Review the source.")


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
        "unconfirmed": "Confirm that these quotations cover comparable products and quantities.",
        "quote_count": "Price ranking requires exactly three quotations.",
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


def show_comparison_blockers(blockers):
    reason_labels = {
        "unconfirmed": "Buyer confirmation required",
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
    st.text(quote_name(record))
    currency = record["currency"]
    if record["line_items"]:
        st.dataframe(pd.DataFrame([
            {
                "Line": line["line_number"],
                "Product": product_display(line),
                "Quantity": amount_display(line["quantity"]),
                "Unit price": amount_display(line["unit_price"], currency),
                "Calculated subtotal": calculated_amount_display(line["calculated_subtotal"], currency),
            }
            for line in record["line_items"]
        ]), hide_index=True)
    else:
        st.text("No product line items.")
    for field, amount in record["charges"].items():
        st.text(f"{QUOTE_LABELS[field]} · {amount_display(amount, currency)}")
    st.text(f"Calculated total · {calculated_amount_display(record['calculated_total'], currency)}")
    st.text(f"Supplier quoted total · {amount_display(record['quoted_total'], currency)}")
    if record["quoted_total_status"] == "mismatch":
        st.text("Calculated total differs from the supplier's quoted total.")


def show_cost_difference(difference, breakdowns):
    quote = breakdowns[difference["quote_id"]]
    reference = breakdowns[difference["compare_to_quote_id"]]
    st.text(f"Price differences for {quote_name(quote)} relative to {quote_name(reference)}")
    amounts = [(line["description"], line["subtotal_difference"]) for line in difference["line_items"]]
    amounts.extend((QUOTE_LABELS[field], value) for field, value in difference["charges"].items())
    amounts.append(("Calculated total", difference["total_difference"]))
    for label, amount in amounts:
        value = Decimal(amount)
        change = "Same amount" if not value else (
            f"{money(value.copy_abs(), difference['currency'])} {'higher' if value > 0 else 'lower'}"
        )
        st.text(f"{label} · {change}")


def show_comparison_answer(answer):
    records = [record for record in answer.results if record["status"] == "ok"]
    if len(records) != len(answer.results):
        st.warning("The comparison tool could not use the requested quotation selection.")
    if answer.status == "not_called":
        st.info("Gemini did not run the comparison lookup. Ask about the group's ranking or name the quotations for a cost breakdown.")
    elif answer.status == "failed":
        st.warning("Gemini could not complete the explanation." + (" The comparison facts are shown below." if records else " Try again."))
    if not records:
        return

    group = records[0]
    if group["ranking_available"]:
        st.text("Price ranking is available.")
        position = 1
        for ties in group["ranked_groups"]:
            suppliers = ", ".join(quote_name(quote) for quote in ties)
            placement = " (tie)" if len(ties) > 1 else ""
            st.text(f"Rank {position}{placement} · {suppliers}")
            position += len(ties)
        if answer.text and any(record["breakdowns"] for record in records):
            st.text(answer.text)
    else:
        st.text("Price ranking is unavailable.")
        show_comparison_blockers(group["blockers"])

    breakdowns = {quote["quote_id"]: quote for record in records for quote in record["breakdowns"]}
    for quote in breakdowns.values():
        show_cost_breakdown(quote)
    for record in records:
        if record["difference"]:
            show_cost_difference(record["difference"], breakdowns)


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
        documents_changed()
    uploaded = st.file_uploader("Or upload three text-based PDFs", type="pdf", accept_multiple_files=True,
                                key=f"upload_{st.session_state.get('upload_version', 0)}", on_change=documents_changed)
    if uploaded:
        documents = [(f.name, f.getvalue()) for f in uploaded]
        st.caption(f"{len(documents)} uploaded file(s) selected")
    else:
        documents = st.session_state.get("documents", [])
        if documents:
            st.caption("Sample quotations selected: " + ", ".join(name for name, _ in documents))
    confirmed = st.checkbox(
        "I confirmed these quotes are for comparable products and quantities.",
        key="buyer_confirmed",
        on_change=confirmation_changed,
    )
    analyze = st.button("Analyze Quotations", type="primary", use_container_width=True)
    st.caption("Text-based PDFs only. Your document text is sent to Google Vertex AI for analysis.")

with right:
    st.subheader("2 · Review the comparison")
    st.info("Review each source before making a purchase decision. AI can make mistakes.")
    if not os.getenv("GOOGLE_API_KEY"):
        st.warning("Add GOOGLE_API_KEY to a .env file in this project, then restart the app. See README for setup.")

if analyze:
    if not os.getenv("GOOGLE_API_KEY"):
        st.error("A Vertex AI Express Mode API key is required to analyze quotations.")
    elif len(documents) != 3:
        st.error("Please select exactly three PDF quotations.")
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
            update_summary(result, items, ranking([q for _, _, q in items], confirmed) is not None)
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
    price_order = ranking(quotes, confirmed)
    eligible = price_order is not None
    products_comparable = comparison_scope_matches(quotes, confirmed)
    st.divider()
    st.caption("SUPPLIER OVERVIEW")
    st.header("Compare the offers")
    if notice := st.session_state.pop("correction_notice", None):
        st.success(notice)
    edit_quote(result)
    positions = {}
    next_position = 1
    for tie in price_order or []:
        positions.update(dict.fromkeys(tie, next_position))
        next_position += len(tie)
    for index, (column, (name, _, q), total, review) in enumerate(zip(st.columns(3), items, totals, reviewed)):
        with column:
            st.metric(show(q.supplier), money(total, q.currency.value), "Lowest calculated total" if eligible and index in price_order[0] else None, delta_color="off")
            if eligible:
                st.caption(f"Price rank: {positions[index]} of {len(quotes)}")
            st.caption("  ·  ".join(
                f"{QUOTE_LABELS[key]}: {show_with_page(getattr(q, key), (None, key) in review.corrected)}"
                for key in ("delivery", "warranty")
            ))
            if (None, "supplier") in review.corrected:
                st.caption(f"Supplier: {show_with_page(q.supplier, corrected=True)}")
            st.caption(f"Source: {name}")
    if not eligible:
        st.warning(
            "Price ranking is disabled. Buyer confirmation, a shared currency, and matching "
            "products and quantities are required. All totals must be calculable and agree with "
            "the quoted totals where provided."
        )
    for (_, _, q), total in zip(items, totals):
        for issue, path in price_warnings(q, total):
            supplier = show(q.supplier)
            if issue == "mismatch":
                st.warning(f"{supplier}: calculated total differs from the quoted total. Review the source.")
            elif path == "quoted_total":
                st.warning(f"{supplier}: quoted total could not be parsed. Review the source.")
            else:
                label = field_label(path)
                reason = "Not specified" if issue == "missing" else "Could not be parsed"
                st.warning(f"{supplier}: {label} · {reason}.")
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
    show_quote_question(result, items, reviewed, confirmed)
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
