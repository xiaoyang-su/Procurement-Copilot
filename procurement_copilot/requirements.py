"""Validated buyer inputs shared by procurement decision workflows."""

import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, field_validator

from .comparison import number, product_key


def read_decimal(value: object) -> Decimal:
    if isinstance(value, str):
        value = number(value)
    elif type(value) is int:
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("Enter a number without units or currency symbols.")
    return value


def read_whole_number(value: object) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        try:
            return int(value)
        except ValueError:
            raise ValueError("Enter a smaller whole number.") from None
    raise ValueError("Enter a non-negative whole number.")


ExactDecimal = Annotated[
    Decimal,
    BeforeValidator(read_decimal),
    PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json"),
]
WholeNumber = Annotated[int, BeforeValidator(read_whole_number), Field(ge=0)]


class RequiredProduct(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    description: str = Field(min_length=1)
    quantity: ExactDecimal = Field(gt=0)


class DeliveryLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: WholeNumber
    unit: Literal["business_days", "calendar_days"]


class ProcurementRequirements(BaseModel):
    model_config = ConfigDict(extra="forbid")
    products: list[RequiredProduct] = Field(min_length=1)
    currency: str
    max_budget: ExactDecimal | None = Field(default=None, ge=0)
    max_delivery: DeliveryLimit | None = None
    minimum_warranty_months: WholeNumber | None = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z]{3}", value):
            raise ValueError("Enter a three-letter currency code such as USD.")
        return value.upper()

    @field_validator("products")
    @classmethod
    def check_duplicate_products(cls, products: list[RequiredProduct]) -> list[RequiredProduct]:
        seen = set()
        for product in products:
            key = product_key(product.description)
            if key in seen:
                raise ValueError(f"Combine duplicate rows for {product.description}.")
            seen.add(key)
        return products
