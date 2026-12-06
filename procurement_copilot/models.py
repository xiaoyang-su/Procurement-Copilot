"""The values returned by the model are facts to review, not verified claims."""

from pydantic import BaseModel, ConfigDict, Field


class ExtractedField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str | None = Field(description="Exact value from the quotation, or null")
    page: int | None = Field(description="1-based source page, or null")


class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: ExtractedField
    quantity: ExtractedField
    unit_price: ExtractedField


class Quotation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier: ExtractedField
    line_items: list[LineItem] = Field(description="Product lines in document order, or an empty list")
    currency: ExtractedField
    shipping: ExtractedField
    tax: ExtractedField
    other_charges: ExtractedField
    quoted_total: ExtractedField
    delivery: ExtractedField
    warranty: ExtractedField
    payment_terms: ExtractedField
    validity: ExtractedField
