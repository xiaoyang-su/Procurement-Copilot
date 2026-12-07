"""Local Streamlit prototype for comparing text-based PDF quotes."""
import os
import hashlib
import json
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
from procurement_copilot.decision import DecisionResult, SourceField, evaluate_decision
from procurement_copilot.evidence import QuoteEvidence
from procurement_copilot.investigation import (
    REEXTRACT_FIELD_TOOL, SEARCH_DOCUMENT_TOOL, SIMULATE_CORRECTION_TOOL,
    REQUIREMENTS_TOOL, DeliveryInvestigation, InvestigationAnswer, TraceEntry, delivery_targets, investigate,
    investigate_delivery,
)
from procurement_copilot.llm import (
    COMPARISON_TOOL, ToolAnswer, ask_comparison, ask_quote_evidence, extract_quote, summarize,
)
from procurement_copilot.pdf_parser import PDFExtractionError, extract_pdf_text
from procurement_copilot.quote_editor import LINE_LABELS, QUOTE_LABELS, edit_quote, show_with_page
from procurement_copilot.requirements import ProcurementRequirements
from procurement_copilot.requirements_form import REQUIREMENTS_KEY, show_requirements_form, show_saved_requirements


MODEL_ERRORS = (genai_errors.APIError, httpx.RequestError, ValidationError, ValueError)
SUMMARY_ERRORS = (*MODEL_ERRORS, KeyError)
SELECT_QUOTATIONS = f"Select {MIN_QUOTATIONS} or {MAX_QUOTATIONS} text-based PDF quotations."
DECISION_LABELS = {
    "recommended": "Recommended offer", "tie": "Tied lowest-cost compliant offers",
    "no_eligible_offer": "No eligible offer", "needs_review": "Needs review",
}


def clear_result():
    st.session_state.pop("result", None)
    st.session_state.pop("evidence_question", None)
    st.session_state.pop("question_mode", None)
    st.session_state.pop("investigation_question", None)
    st.session_state.pop("correction_notice", None)
    st.session_state.pop("edit_quotes", None)
    for key in list(st.session_state):
        if key.startswith("correction_"):
            del st.session_state[key]


def uploaded_documents_changed():
    st.session_state.pop("sample_documents", None)
    clear_result()


def load_sample_quotations():
    paths = sorted((BASE / "data" / "samples").glob("*.pdf"))
    st.session_state["sample_documents"] = [(p.name, p.read_bytes()) for p in paths]
    st.session_state["upload_version"] = st.session_state.get("upload_version", 0) + 1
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


def show_investigation(result, evidence, comparison, requirements, decision):
    st.subheader("Ask about the quotations")
    snapshot = requirements.model_dump() if requirements is not None else None
    if "investigation" in result and result["investigation"][0] != snapshot:
        result.pop("investigation")

    with st.form("investigation"):
        question = st.text_input(
            "Ask about prices, requirements, or evidence", key="investigation_question", max_chars=1200,
            placeholder="Which offer is cheapest, and does it meet my delivery requirement?",
        )
        submitted = st.form_submit_button("Investigate", type="primary")
    if submitted:
        for key in ("investigation", "evidence_answer", "comparison_answer"):
            result.pop(key, None)
        if not question.strip():
            st.info("Enter a question to investigate.")
        else:
            try:
                with st.spinner("Investigating the current quotations…"):
                    answer = investigate(create_client(), evidence, comparison, requirements, decision, question.strip())
                result["investigation"] = (snapshot, answer)
            except (*MODEL_ERRORS, KeyError):
                st.warning("The investigation could not start. Check your Gemini connection and try again.")
    return st.container()


def show_investigation_answer(answer, *, show_status=True):
    messages = {
        "partial": "Some findings need review.",
        "unsupported": "Ask about the current quotations, their prices or evidence, or your saved requirements.",
        "clarify": "Specify the supplier, product, or term you want to investigate.",
        "budget_exhausted": "The investigation reached its limit. Try a narrower question.",
        "timeout": "Gemini timed out during the investigation. Try again or use a quotation lookup.",
        "model_error": "Gemini could not complete the investigation. Check model access and try again.",
        "invalid_response": "The investigation could not verify a complete response. Try again or use a quotation lookup.",
    }
    if show_status and answer.status in messages:
        display = st.info if answer.status in {"clarify", "unsupported"} else st.warning
        display(messages[answer.status])
    for finding in answer.findings:
        record = finding.result
        if finding.tool == SEARCH_DOCUMENT_TOOL:
            if record["status"] == "no_matches":
                st.info("No matching delivery clause was found in that quotation.")
            else:
                for hit in record["hits"]:
                    supplier = record["supplier"] or record["file_name"]
                    st.text(f"{supplier} ({record['file_name']}) · Page {hit['page']}")
                    with st.expander(f"View searched excerpt · page {hit['page']}"):
                        st.text(hit["excerpt"])
        elif finding.tool == REEXTRACT_FIELD_TOOL:
            status = record["status"]
            if record.get("file_name"):
                st.text(quote_name(record))
            if status == "verified":
                st.success(f"Verified candidate delivery · {record['days']} {record['unit']}")
            else:
                st.warning({
                    "fee_unverified": "The clause does not establish that expedited delivery is included without extra charge.",
                    "quantity_not_met": "The quoted quantity does not meet the expedited delivery minimum.",
                    "quantity_unverified": "The quoted quantity could not be verified against the expedited delivery minimum.",
                    "scope_unverified": "The expedited clause does not establish delivery for the entire quoted order.",
                    "conflicting_terms": "Several delivery or fee clauses need buyer review.",
                    "term_not_found": "No supported delivery term was found in the selected excerpts.",
                }.get(status, "The delivery clause needs buyer review."))
            if record.get("page"):
                st.text(f"Page {record['page']} · {record['excerpt']}")
            if record.get("evidence"):
                with st.expander("View delivery evidence"):
                    for source in record["evidence"]:
                        st.text(f"Page {source['page']} · {source['excerpt']}")
            if status == "verified" and record.get("required_quantity") is not None:
                st.text(f"Quantity condition · {record['confirmed_quantity']} verified · "
                        f"{record['required_quantity']} required · No additional charge verified")
        elif finding.tool == SIMULATE_CORRECTION_TOOL:
            show_simulated_decision(record)
        elif finding.tool == COMPARISON_TOOL:
            st.caption("Price facts from the current quotation data")
            show_comparison_answer(ToolAnswer("answered", [record]))
            if record["intent"] == "totals":
                for quote in record["breakdowns"]:
                    if quote["quoted_total_status"] == "mismatch":
                        st.text(f"{quote_name(quote)} · Quoted total differs from the calculated total.")
        elif finding.tool == REQUIREMENTS_TOOL:
            show_investigated_requirements(record)
        else:
            show_evidence_answer(ToolAnswer("answered", [record]))
    if answer.trace:
        with st.expander("Investigation trace"):
            st.dataframe([{
                "Turn": entry.turn, "Tool": entry.tool, "Target": entry.target, "Result": entry.status,
                "Result ID": entry.result_id, "Elapsed (ms)": entry.elapsed_ms, "Diagnostic": entry.diagnostic,
            } for entry in answer.trace], hide_index=True)


def show_simulated_decision(record):
    if record["status"] != "simulated":
        st.warning(record.get("reason", "The candidate correction could not be simulated."))
        return
    st.subheader("Temporary delivery correction")
    if record["decision"] == "tie":
        st.info("The simulated result is a tie between compliant offers.")
        for offer in record["selected"]:
            st.text(f"{quote_name(offer)} · {calculated_amount_display(offer['total'], record['currency'])}")
    elif record["selected"]:
        for offer in record["selected"]:
            st.success(f"Simulated recommendation · {quote_name(offer)} · "
                       f"{calculated_amount_display(offer['total'], record['currency'])}")
    else:
        st.warning(f"Simulated outcome · {record['decision']} · {record['reason']}")
    st.text(f"Candidate delivery · {record['candidate_delivery']} · Page {record['page']}")
    if record["original_delivery"]:
        st.text(f"Initial delivery check · {record['original_delivery'][0]['status']} · "
                f"{record['original_delivery'][0]['reason']}")
    st.text(record["excerpt"])
    if record["savings"] is not None:
        value = Decimal(record["savings"])
        st.text(f"Difference between preliminary and simulated recommended totals · {money(abs(value), record['currency'])}")
    st.caption("This is a temporary simulation. Review the clause and confirm any quotation change using Edit extracted values.")


def show_delivery_workflow(result, items, evidence, comparison, requirements, decision):
    show_procurement_decision(decision, heading="Initial Procurement Decision")
    targets = delivery_targets(requirements, decision)
    snapshot = {
        "requirements": requirements.model_dump(mode="json"),
        "quotations": [{
            "file": name, "quote": review.quote.model_dump(mode="json"),
            "corrections": sorted(review.corrected, key=str),
            "pages": [(page.page_number, page.text) for page in pages],
        } for name, pages, review in items],
    }
    key = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    saved_key, investigation = result.get("delivery_investigation", (None, None))
    if saved_key != key or not targets:
        result.pop("delivery_investigation", None)
        investigation = None

    st.subheader("Agentic Investigation")
    unavailable = None
    if requirements.max_delivery is None:
        unavailable = "Save a delivery limit to investigate expedited delivery."
    elif decision.status != "recommended":
        unavailable = "This investigation starts from a single initial recommendation."
    elif not targets:
        unavailable = "No competing offer could change the initial recommendation through expedited delivery alone."
    elif not os.getenv("GOOGLE_API_KEY"):
        unavailable = "Add a Vertex AI API key to run the investigation."

    if unavailable:
        st.info(unavailable)
    else:
        label = "Retry Investigation" if investigation and investigation.outcome == "failed" else "Run Investigation"
        if st.button(label, key="run_delivery_investigation"):
            try:
                with st.spinner("Investigating expedited delivery…"):
                    investigation = investigate_delivery(
                        create_client(), evidence, comparison, requirements, decision, items, targets,
                    )
            except (*MODEL_ERRORS, KeyError) as exc:
                trace = (TraceEntry(0, "Gemini", "Client setup", "model_error", 0,
                                    diagnostic=type(exc).__name__),)
                investigation = DeliveryInvestigation("failed", InvestigationAnswer("model_error", (), trace))
            result["delivery_investigation"] = (key, investigation)
            st.rerun()

    if investigation is not None:
        st.markdown("**Investigation Outcome**")
        if investigation.outcome == "no_new_evidence":
            st.info("No new material evidence")
        elif investigation.outcome == "new_evidence":
            st.success("New evidence found")
        elif investigation.outcome == "conflict":
            st.warning("Conflict unresolved · Needs Review")
        else:
            reason = {
                "timeout": "Gemini timed out.", "model_error": "Gemini could not complete the investigation.",
                "budget_exhausted": "The investigation reached its execution limit.",
                "invalid_response": "Gemini returned an invalid response.",
            }.get(investigation.answer.status, "The investigation did not finish checking all target offers.")
            st.error(f"Investigation failed · {reason}")
        show_investigation_answer(investigation.answer, show_status=False)

    show_revised_procurement_decision(investigation, decision, items, unavailable)


def show_revised_procurement_decision(investigation, decision, items, unavailable):
    st.subheader("Revised Procurement Decision")
    if investigation is None:
        st.info("No investigation was run." if unavailable else "Run the investigation to check for a proposed revision.")
    elif investigation.outcome == "conflict":
        st.warning("Revision pending buyer review.")
    elif investigation.revised is None:
        st.info("Initial recommendation retained.")
    else:
        st.caption("Simulation only. Use Edit extracted values to confirm a change.")
        for correction in investigation.corrections:
            index = correction["quote_index"]
            offer = decision.offers[index]
            original = items[index][2].quote.delivery.value or "Not specified"
            st.text(f"Proposed delivery · {offer.supplier} ({offer.file_name}) · {original} → "
                    f"{correction['days']} {correction['unit']} · Page {correction['page']}")
            st.text(correction["excerpt"])
        initial = decision.offers[decision.selected[0]]
        st.text(f"Initial recommendation · {initial.supplier} · {money(initial.total, decision.currency)}")
        revised = investigation.revised
        show_procurement_decision(revised, show_details=False)
        if revised.status == "recommended":
            revised_total = revised.offers[revised.selected[0]].total
            delta = initial.total - revised_total
            st.text(f"Difference from initial recommendation · {money(abs(delta), decision.currency)}")


def show_investigated_requirements(record):
    if record["status"] == "requirements_missing":
        st.info("Save procurement requirements to investigate eligibility or a recommendation.")
        return
    if record["view"] == "requirements":
        show_saved_requirements(ProcurementRequirements.model_validate(record["requirements"]))
        return

    if record["view"] == "decision":
        st.text(f"{DECISION_LABELS[record['decision']]} · {record['reason']}")
        offers = record["offers"]
        for offer in offers:
            if offer["quote_id"] in record["selected"]:
                st.text(f"{quote_name(offer)} · {calculated_amount_display(offer['total'], record['currency'])}")
            if offer["quote_id"] in record["blocking"]:
                st.text(f"Open checks · {quote_name(offer)}")
    else:
        offer = record["offer"]
        offers = [offer]
        st.text(f"{quote_name(offer)} · Requirements eligibility · {offer['eligibility']}")
        checks = offer["checks"]
        highlights = [check for check in checks if check["status"] != "PASS"] or checks
        for check in highlights:
            st.text(f"{check['label']} · {check['status']} · {check['reason']}")

    for offer in offers:
        with st.expander(f"Investigation requirements sources · {quote_name(offer)}"):
            sources = []
            for check in offer["checks"]:
                st.text(f"{check['label']} · {check['status']}\n{check['reason']}")
                sources.extend(SourceField(**source) for source in check["sources"])
            show_requirement_sources(offer["file_name"], sources)


def show_quote_question(result, evidence, comparison):
    with st.expander("Quotation lookup modes"):
        mode = st.radio("Question mode", ("Find evidence", "Explain prices"),
                        horizontal=True, key="question_mode")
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
        result.pop("investigation", None)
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
            try:
                with st.spinner("Looking up quote evidence…"):
                    result["evidence_answer"] = ask_quote_evidence(create_client(), evidence, question.strip())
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


def show_comparison_blockers(blockers, *, overview=False):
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
            rows.append(f"{reason_labels[reason]} · {comparison_blocker_text(blocker)}")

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
        rows.append(f"{reason_labels['currency_mismatch']} · {grouped_blocker_details(by_currency, labels, 'detail')}")
    if products := grouped.get("product_mismatch"):
        by_product = group_blockers(products, lambda blocker: product_key(blocker["product"]))
        rows.append(f"{reason_labels['product_mismatch']} · {grouped_blocker_details(by_product, labels, 'product')}")
    by_product = group_blockers(grouped.get("quantity_mismatch", []), lambda blocker: product_key(blocker["product"]))
    for matches in by_product.values():
        product = matches[0]["product"].strip()
        by_quantity = group_blockers(matches, lambda blocker: Decimal(blocker["quantity"]))
        rows.append(f"{reason_labels['quantity_mismatch']} — {product} · "
                    f"{grouped_blocker_details(by_quantity, labels, 'quantity')}")

    visible_rows = rows[:3] if overview else rows
    st.text("\n".join(visible_rows))
    if len(rows) > len(visible_rows):
        st.caption("Open ranking details to see all reasons.")
    details = blockers if overview else [blocker for matches in grouped.values() for blocker in matches]
    if details:
        with st.expander("Ranking details" if overview else "Affected fields"):
            for blocker in details:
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
                show_comparison_blockers(record["blockers"])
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


def show_supplier_overview(items, reviewed, comparison, group):
    quotes = [q for _, _, q in items]
    st.header("Supplier comparison")
    if notice := st.session_state.pop("correction_notice", None):
        st.success(notice)
    if not group["ranking_available"]:
        st.warning("Price ranking is unavailable.")
        show_comparison_blockers(group["blockers"], overview=True)
    st.caption("Calculated totals include line items, shipping, tax, and other charges.")

    positions = {}
    next_position = 1
    for tie in group["ranked_groups"] or []:
        positions.update(dict.fromkeys((entry["quote_id"] for entry in tie), (next_position, len(tie) > 1)))
        next_position += len(tie)

    with st.container(key="supplier_overview"):
        columns = st.columns(len(quotes))
        for column, (name, _, q), review, entry in zip(columns, items, reviewed, comparison.catalog):
            with column, st.container(border=True):
                position, tied = positions.get(entry["quote_id"], (None, False))
                supplier = show(q.supplier)
                if (None, "supplier") in review.corrected:
                    supplier = show_with_page(q.supplier, corrected=True)
                st.metric(supplier, money(calculated_total(q), q.currency.value))
                terms = []
                if position is not None:
                    tie_label = " (tie)" if tied else ""
                    rank = f"Price rank: {position} of {len(quotes)}{tie_label}"
                    if position == 1:
                        lowest = "Tied for lowest calculated total" if tied else "Lowest calculated total"
                        rank += f" · **{lowest}**"
                    terms.append(rank)
                for key in ("delivery", "warranty"):
                    value = show_with_page(getattr(q, key), (None, key) in review.corrected)
                    terms.append(f"**{QUOTE_LABELS[key]}** · {value}")
                st.markdown("  \n".join(terms))
                st.caption(name)

    if comparison_scope_matches(quotes):
        fastest = term_leaders(quotes, "delivery", highest=False)
        longest = term_leaders(quotes, "warranty", highest=True)
        if fastest:
            st.write("**Fastest stated delivery:** " + ", ".join(fastest))
        if longest:
            st.write("**Longest stated warranty:** " + ", ".join(longest) + ". Check coverage and conditions in the source PDF.")


def show_procurement_decision(decision: DecisionResult, *, heading=None, show_details=True):
    if heading:
        st.subheader(heading)
    display = {"recommended": st.success, "tie": st.info}.get(decision.status, st.warning)
    display(DECISION_LABELS[decision.status])
    st.write(decision.reason)
    for index in decision.selected:
        offer = decision.offers[index]
        st.text(f"{offer.supplier} ({offer.file_name}) · {money(offer.total, decision.currency)}")
    if decision.blocking:
        st.text("Resolve open checks for " + ", ".join(
            f"{decision.offers[index].supplier} ({decision.offers[index].file_name})"
            for index in decision.blocking
        ) + ".")
    if not show_details:
        return
    st.caption("Based on verified quotation fields and saved buyer corrections. The buyer makes the final decision.")

    matrix = {}
    for index, offer in enumerate(decision.offers, 1):
        heading = f"{index}. {offer.supplier}"
        matrix[heading] = {
            **{check.label: f"{check.status} · {check.reason}" for check in offer.checks},
            "Requirements eligibility": offer.eligibility,
            offer.price.label: f"{offer.price.status} · {offer.price.reason}",
        }
    st.dataframe(pd.DataFrame(matrix), use_container_width=True)

    for offer in decision.offers:
        with st.expander(f"Requirements details · {offer.supplier} ({offer.file_name})"):
            for check in (*offer.checks, offer.price):
                st.text(f"{check.label} · {check.status}\n{check.reason}")
            show_requirement_sources(offer.file_name, (
                source for check in (*offer.checks, offer.price) for source in check.sources
            ))


def show_requirement_sources(file_name, sources):
    for source in dict.fromkeys(sources):
        location = f" · p. {source.page}" if source.page is not None else ""
        origin = "Buyer correction" if source.corrected else "AI extraction"
        verification = "PDF excerpt verified" if source.excerpt else "PDF excerpt unavailable"
        value = source.value or "Not specified"
        st.text(f"{source.path} · {value} · {file_name}{location} · {origin} · {verification}")
        if source.excerpt:
            st.text(source.excerpt)


def show_quotation_tables(items, reviewed):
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
    with st.expander("Quotation terms"):
        st.dataframe(pd.DataFrame(table).set_index("Field"), use_container_width=True)
    for (name, _, q), review in zip(items, reviewed):
        with st.expander(f"Line items · {show(q.supplier)} ({name})"):
            st.caption(f"Currency: {show_with_page(q.currency, (None, 'currency') in review.corrected)}")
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


load_dotenv()
BASE = Path(__file__).resolve().parent
st.set_page_config(page_title="Procurement Copilot", page_icon="◈", layout="wide")
st.markdown("""<style>
.block-container {max-width: 1200px;}
.st-key-supplier_overview [data-testid="stMetricLabel"] p {font-size: 1rem; font-weight: 600; white-space: normal;}
.st-key-supplier_overview [data-testid="stMetricValue"] > div,
[data-testid="stText"] {white-space: pre-wrap; overflow-wrap: anywhere;}
.st-key-supplier_overview p, [data-testid="stExpander"] summary p {overflow-wrap: anywhere;}
</style>""", unsafe_allow_html=True)
st.title("Compare supplier quotations")

with st.container(border=True):
    files, controls = st.columns([2, 1])
    with files:
        uploaded = st.file_uploader(
            "Upload two or three text-based PDFs", type="pdf", accept_multiple_files=True,
            key=f"upload_{st.session_state.get('upload_version', 0)}", on_change=uploaded_documents_changed,
        )
        samples = st.session_state.get("sample_documents", [])
        documents = [(f.name, f.getvalue()) for f in uploaded] if uploaded else samples
        if samples:
            st.caption("Sample quotations")
            st.text("\n".join(f"📄 {name}" for name, _ in samples))
    with controls:
        st.button("Load Sample Quotations", on_click=load_sample_quotations)
        valid_count = supported_quote_count(len(documents))
        st.caption(f"Selected PDFs: {len(documents)}")
        if documents and not valid_count:
            st.info(SELECT_QUOTATIONS)
        if not os.getenv("GOOGLE_API_KEY"):
            st.warning("Add GOOGLE_API_KEY to a .env file in this project, then restart the app. See README for setup.")
        analyze = st.button("Analyze Quotations", type="primary", disabled=not valid_count)
        st.write("Your document text is sent to Google Vertex AI for analysis.")

show_requirements_form()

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
    evidence_items = [(name, pages, review) for (name, pages, _), review in zip(items, reviewed)]
    evidence = QuoteEvidence(evidence_items)
    comparison = ComparisonLookup([(name, quote) for name, _, quote in items],
                                  quote_ids=[entry["quote_id"] for entry in evidence.catalog])
    group = comparison.get_comparison_result({})
    show_supplier_overview(items, reviewed, comparison, group)
    requirements = st.session_state.get(REQUIREMENTS_KEY)
    decision = evaluate_decision(requirements, evidence_items) if requirements is not None else None
    if decision is not None:
        show_delivery_workflow(result, evidence_items, evidence, comparison, requirements, decision)
    else:
        result.pop("delivery_investigation", None)
    investigation_output = show_investigation(result, evidence, comparison, requirements, decision)
    show_quote_question(result, evidence, comparison)
    if "investigation" in result:
        with investigation_output:
            show_investigation_answer(result["investigation"][1])
    st.subheader("AI procurement summary")
    if result["summary_stale"] or result["summary"] is None:
        if st.button("Generate summary from current values"):
            update_summary(result, items, group["ranking_available"])
    if result["summary_stale"] and result["summary"]:
        st.warning("AI summary is out of date. Regenerate it to include the current comparison.")
        with st.expander("Previous AI summary"):
            st.write(result["summary"])
    elif result["summary"]:
        st.info(result["summary"])
    st.caption("AI summary of quotation prices and terms. Verify assumptions and terms against the source PDFs.")
    st.subheader("Quotation details")
    show_quotation_tables(items, reviewed)
    if result["corrections"]:
        with st.expander("Original AI extraction"):
            for index in result["corrections"]:
                name, _, original = result["originals"][index]
                st.markdown(f"**{name}**")
                st.json(original.model_dump(), expanded=False)
    st.subheader("Source PDFs")
    for index, ((name, pages, _), (_, content)) in enumerate(zip(items, documents)):
        with st.expander(name):
            st.download_button("Download PDF", content, file_name=name, mime="application/pdf", key=f"source_pdf_{index}")
            for page in pages:
                st.markdown(f"**Page {page.page_number}**")
                st.text(page.text or "No extractable text on this page.")
    edit_quote(result)
