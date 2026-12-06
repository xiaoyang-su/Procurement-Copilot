"""Streamlit form for the buyer's session-scoped requirements."""

import streamlit as st
from pydantic import ValidationError

from .comparison import money
from .requirements import ProcurementRequirements, read_whole_number


REQUIREMENTS_KEY = "procurement_requirements"
DRAFT_PREFIX = "requirements_draft_"
ROW_COUNT_KEY = f"{DRAFT_PREFIX}rows"
DELIVERY_UNITS = {"Business days": "business_days", "Calendar days": "calendar_days"}


def clear_requirements():
    st.session_state.pop(REQUIREMENTS_KEY, None)
    for key in list(st.session_state):
        if key.startswith(DRAFT_PREFIX):
            del st.session_state[key]


def show_saved_requirements(saved: ProcurementRequirements):
    delivery = "Not specified"
    if saved.max_delivery is not None:
        unit = saved.max_delivery.unit.replace("_", " ")
        delivery = f"{saved.max_delivery.days} {unit}"
    budget = "Not specified" if saved.max_budget is None else money(saved.max_budget, saved.currency)
    months = saved.minimum_warranty_months
    warranty = "Not specified" if months is None else f"{months} months"
    st.caption("Saved requirements for this session")
    st.text("\n".join([
        *(f"{product.quantity:f} × {product.description}" for product in saved.products),
        f"Currency: {saved.currency}",
        f"Maximum budget: {budget}",
        f"Maximum delivery time: {delivery}",
        f"Minimum warranty: {warranty}",
    ]))


def show_requirements_form():
    row_count = st.session_state.get(ROW_COUNT_KEY, 1)
    with st.expander("Procurement requirements (optional)"):
        products = []
        feedback = {}
        with st.form("procurement_requirements_form"):
            st.caption("Leave optional limits blank to leave them unspecified. Clear both fields to omit a product row.")

            def text_field(location, label, widget_name, *, column=st):
                value = column.text_input(label, key=f"{DRAFT_PREFIX}{widget_name}")
                feedback[location] = column.empty()
                return value.strip()

            for row in range(1, row_count + 1):
                description_column, quantity_column = st.columns([3, 1])
                index = len(products)
                description = text_field(("products", index, "description"), f"Product {row}",
                                         f"product_{row}", column=description_column)
                quantity = text_field(("products", index, "quantity"), f"Quantity {row}",
                                      f"quantity_{row}", column=quantity_column)
                if description or quantity:
                    products.append({"description": description, "quantity": quantity})
            feedback[("products",)] = st.empty()

            currency = text_field(("currency",), "Currency code", "currency")
            budget = text_field(("max_budget",), "Maximum budget (optional)", "budget")
            value_column, unit_column = st.columns([3, 1])
            delivery_days = text_field(("max_delivery", "days"), "Maximum delivery time (optional)",
                                       "delivery", column=value_column)
            delivery_unit = unit_column.selectbox("Delivery unit", list(DELIVERY_UNITS), index=None,
                                                  key=f"{DRAFT_PREFIX}delivery_unit")
            feedback[("max_delivery", "unit")] = unit_column.empty()
            value_column, unit_column = st.columns([3, 1])
            warranty = text_field(("minimum_warranty_months",), "Minimum warranty (optional)",
                                  "warranty", column=value_column)
            warranty_unit = unit_column.selectbox("Warranty unit", ["Months", "Years"], index=None,
                                                  key=f"{DRAFT_PREFIX}warranty_unit")
            warranty_unit_feedback = unit_column.empty()
            save = st.form_submit_button("Save requirements", type="primary")
            add = st.form_submit_button("Add product")

        if add:
            st.session_state[ROW_COUNT_KEY] = row_count + 1
            st.rerun()

        if save:
            warranty_months = None
            warranty_valid = True
            if warranty:
                if warranty_unit is None:
                    warranty_unit_feedback.error("Select months or years.")
                    warranty_valid = False
                try:
                    warranty_months = read_whole_number(warranty) * (12 if warranty_unit == "Years" else 1)
                except ValueError as error:
                    feedback[("minimum_warranty_months",)].error(str(error))
                    warranty_valid = False

            try:
                validated = ProcurementRequirements.model_validate({
                    "products": products,
                    "currency": currency,
                    "max_budget": budget or None,
                    "max_delivery": {
                        "days": delivery_days,
                        "unit": DELIVERY_UNITS.get(delivery_unit),
                    } if delivery_days else None,
                    "minimum_warranty_months": warranty_months,
                })
            except ValidationError as error:
                for detail in error.errors():
                    location = detail["loc"]
                    message = detail["msg"].removeprefix("Value error, ")
                    if location == ("products",) and detail["type"] == "too_short":
                        message = "Enter at least one product and quantity."
                    elif location[-1] == "description":
                        message = "Enter a product description."
                    elif location == ("max_delivery", "unit"):
                        message = "Select business days or calendar days."
                    feedback[location].error(message)
            else:
                if warranty_valid:
                    st.session_state[REQUIREMENTS_KEY] = validated

        st.button("Clear requirements", on_click=clear_requirements)
        if (saved := st.session_state.get(REQUIREMENTS_KEY)) is not None:
            show_saved_requirements(saved)
