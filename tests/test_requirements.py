from decimal import Decimal

import pytest
from pydantic import ValidationError

from procurement_copilot.requirements import ProcurementRequirements


def requirements(**overrides):
    inputs = {
        "products": [{"description": "Monitor", "quantity": "20"}],
        "currency": "USD",
    }
    return ProcurementRequirements.model_validate(inputs | overrides)


def test_requirements_have_exact_quantities_and_optional_limits():
    saved = requirements(
        products=[
            {"description": "  Monitor  ", "quantity": "20"},
            {"description": "Cable", "quantity": "1,234.50"},
            {"description": "Wire", "quantity": "0.000000001"},
        ],
        currency=" eur ",
    )
    assert [product.description for product in saved.products] == ["Monitor", "Cable", "Wire"]
    assert [product.quantity for product in saved.products] == [
        Decimal("20"), Decimal("1234.50"), Decimal("0.000000001"),
    ]
    assert saved.currency == "EUR"
    assert saved.max_budget is saved.max_delivery is saved.minimum_warranty_months is None
    assert ProcurementRequirements.model_validate_json(saved.model_dump_json()) == saved


@pytest.mark.parametrize("unit", ["business_days", "calendar_days"])
def test_explicit_zeroes_and_delivery_units(unit):
    saved = requirements(
        max_budget="0.00", max_delivery={"days": "0", "unit": unit}, minimum_warranty_months=0,
    )
    assert saved.max_budget == Decimal("0.00")
    assert saved.max_delivery.model_dump() == {"days": 0, "unit": unit}
    assert saved.minimum_warranty_months == 0


@pytest.mark.parametrize("overrides, location", [
    ({"products": []}, ("products",)),
    ({"products": [{"description": "  ", "quantity": "20"}]}, ("products", 0, "description")),
    ({"products": [{"description": "Monitor"}]}, ("products", 0, "quantity")),
    ({"products": [{"description": "Monitor", "quantity": "0"}]}, ("products", 0, "quantity")),
    ({"products": [{"description": "Monitor", "quantity": True}]}, ("products", 0, "quantity")),
    ({"products": [{"description": "Office Monitor", "quantity": "20"},
                   {"description": "office   monitor", "quantity": "4"}]}, ("products",)),
    ({"currency": ""}, ("currency",)),
    ({"currency": "u d"}, ("currency",)),
    ({"currency": "US1"}, ("currency",)),
    ({"currency": "uſd"}, ("currency",)),
    ({"max_budget": "USD 4100"}, ("max_budget",)),
    ({"max_budget": Decimal("-1")}, ("max_budget",)),
    ({"max_budget": Decimal("NaN")}, ("max_budget",)),
    ({"max_delivery": {"days": 7, "unit": "days"}}, ("max_delivery", "unit")),
    ({"max_delivery": {"days": 7}}, ("max_delivery", "unit")),
    ({"max_delivery": {"days": "1.5", "unit": "business_days"}}, ("max_delivery", "days")),
    ({"minimum_warranty_months": -1}, ("minimum_warranty_months",)),
])
def test_rejects_invalid_requirements(overrides, location):
    with pytest.raises(ValidationError) as error:
        requirements(**overrides)
    assert error.value.errors()[0]["loc"] == location
