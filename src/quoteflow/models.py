"""Pydantic models for customers, line items and quotations."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from quoteflow.pricing import DEFAULT_VAT_RATE

# Decimal inputs accept JSON numbers, strings or Decimals. Floats are converted
# through their string representation so 19.99 stays exactly 19.99.
Money = Annotated[Decimal, Field(allow_inf_nan=False)]


class _Base(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _floats_via_str(cls, value: object) -> object:
        if isinstance(value, float):
            return str(value)
        if isinstance(value, str) and chr(0) in value:
            # PostgreSQL text and JSON cannot store NUL characters.
            raise ValueError("text must not contain NUL characters")
        return value


class Customer(_Base):
    """Customer details stored on a quotation."""

    name: str = Field(min_length=1, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)
    tax_registration_number: str | None = Field(default=None, max_length=50)


class CustomerRecord(Customer):
    """A saved customer that quotations can refer to."""

    id: str
    created_at: datetime

    def details(self) -> Customer:
        """Snapshot of the customer's details for a quotation."""
        return Customer.model_validate(self.model_dump(exclude={"id", "created_at"}))


class LineItemIn(_Base):
    """A line item as submitted by the client."""

    description: str = Field(min_length=1, max_length=500)
    quantity: Money = Field(gt=0)
    unit_price: Money = Field(ge=0)
    discount_percent: Money = Field(default=Decimal("0"), ge=0, le=100)
    discount_amount: Money | None = Field(default=None, ge=0)
    vat_exempt: bool = False

    @model_validator(mode="after")
    def _one_discount_kind(self) -> LineItemIn:
        if self.discount_amount is not None and self.discount_percent != 0:
            raise ValueError("use either discount_percent or discount_amount, not both")
        return self


class QuotationCreate(_Base):
    """Request body for creating a quotation."""

    customer: Customer | None = None
    customer_id: str | None = Field(default=None, min_length=1, max_length=64)
    items: list[LineItemIn] = Field(min_length=1, max_length=500)
    vat_rate: Money = Field(default=DEFAULT_VAT_RATE, ge=0, le=100)
    discount_percent: Money = Field(default=Decimal("0"), ge=0, le=100)
    currency: str = Field(default="AED", pattern=r"^[A-Z]{3}$")
    valid_until: date | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _one_customer(self) -> QuotationCreate:
        if (self.customer is None) == (self.customer_id is None):
            raise ValueError("provide exactly one of customer or customer_id")
        return self


class LineItemOut(BaseModel):
    """A line item with its computed amounts."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    discount_percent: Decimal
    vat_exempt: bool
    gross: Decimal
    line_discount: Decimal
    quotation_discount: Decimal
    discount: Decimal
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    total: Decimal


class QuotationTotalsOut(BaseModel):
    subtotal: Decimal
    discount_total: Decimal
    net_total: Decimal
    vat_total: Decimal
    grand_total: Decimal


class Quotation(BaseModel):
    """A stored quotation with computed pricing."""

    id: str
    number: str
    created_at: datetime
    customer: Customer
    customer_id: str | None = None
    items: list[LineItemOut]
    vat_rate: Decimal
    discount_percent: Decimal
    currency: str
    valid_until: date | None = None
    notes: str | None = None
    totals: QuotationTotalsOut


def utcnow() -> datetime:
    return datetime.now(UTC)
