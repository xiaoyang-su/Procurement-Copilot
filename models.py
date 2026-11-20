"""The values returned by the model are facts to review, not verified claims."""

from pydantic import BaseModel, ConfigDict, Field


class ExtractedField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str | None = Field(description="Exact value from the quotation, or null")
    page: int | None = Field(description="1-based source page, or null")


class Quotation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier: ExtractedField
    product: ExtractedField
    quantity: ExtractedField
    currency: ExtractedField
    unit_price: ExtractedField
    shipping: ExtractedField
    tax: ExtractedField
    other_charges: ExtractedField
    quoted_total: ExtractedField
    delivery: ExtractedField
    warranty: ExtractedField
    payment_terms: ExtractedField
    validity: ExtractedField
