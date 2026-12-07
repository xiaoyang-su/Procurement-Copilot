"""Shared input and output contracts for the quotation benchmark."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from procurement_copilot.comparison import supported_quote_count
from procurement_copilot.decision import CheckStatus, DecisionStatus
from procurement_copilot.models import Quotation
from procurement_copilot.requirements import ProcurementRequirements


class BenchmarkModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseInput(BenchmarkModel):
    case_id: str = Field(pattern=r"^[a-z]+-[0-9]+$")
    files: list[str]
    requirements: ProcurementRequirements

    @field_validator("files")
    @classmethod
    def validate_files(cls, files):
        if not supported_quote_count(len(files)) or len(files) != len(set(files)):
            raise ValueError("A benchmark case requires two or three distinct PDFs.")
        if any(Path(name).name != name or ":" in name or "\\" in name or not name.endswith(".pdf") for name in files):
            raise ValueError("Quotation files must be local PDF filenames.")
        return files


class Citation(BenchmarkModel):
    filename: str
    page: int
    excerpt: str


class Check(BenchmarkModel):
    key: str
    status: CheckStatus
    reason: str
    evidence: list[Citation]


class OfferOutput(BenchmarkModel):
    filename: str
    quotation: Quotation
    calculated_total: str | None
    eligibility: CheckStatus
    checks: list[Check]

    @field_validator("checks")
    @classmethod
    def unique_checks(cls, checks):
        if len({check.key for check in checks}) != len(checks):
            raise ValueError("Duplicate check keys.")
        return checks


class CaseOutput(BenchmarkModel):
    offers: list[OfferOutput]
    status: DecisionStatus
    selected: list[str]
    reason: str
    evidence: list[Citation]

    @model_validator(mode="after")
    def validate_offers_and_selection(self):
        files = {offer.filename for offer in self.offers}
        if len(files) != len(self.offers) or not supported_quote_count(len(files)):
            raise ValueError("Report each quotation exactly once.")
        count = len(self.selected)
        if (len(set(self.selected)) != count or not set(self.selected) <= files
                or (self.status == "recommended" and count != 1)
                or (self.status == "tie" and count < 2)
                or (self.status in {"needs_review", "no_eligible_offer"} and count)):
            raise ValueError("Selection does not correspond to decision status.")
        return self


def check_keys(requirements):
    keys = [f"product_{index}" for index in range(1, len(requirements.products) + 1)] + ["currency"]
    if requirements.max_budget is not None:
        keys.append("budget")
    if requirements.max_delivery is not None:
        keys.append("delivery")
    if requirements.minimum_warranty_months is not None:
        keys.append("warranty")
    return [*keys, "price"]
