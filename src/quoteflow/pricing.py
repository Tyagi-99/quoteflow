"""Pure-Python quotation pricing with automatic VAT.

All money is handled with :class:`decimal.Decimal` and rounded to 2 decimal
places using ``ROUND_HALF_UP``.

Calculation order for each line:

1. ``gross = round(quantity * unit_price)``
2. ``discount = round(gross * discount_percent / 100)`` (or a fixed discount amount)
3. ``net = gross - discount``
4. ``vat = round(net * vat_rate / 100)`` unless the line is VAT-exempt
5. ``total = net + vat``

An optional quotation-level discount percent is applied to each line's net
amount after line discounts (``round(net * percent / 100)`` per line), and VAT
is charged on the amount after all discounts.

Quotation totals are the sums of the already-rounded line amounts, so the
printed lines always add up exactly to the totals.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

TWO_PLACES = Decimal("0.01")
HUNDRED = Decimal("100")

#: Default VAT rate in percent (UAE standard rate).
DEFAULT_VAT_RATE = Decimal("5")


class PricingError(ValueError):
    """Raised when pricing inputs are invalid."""


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Convert a value to ``Decimal`` without going through binary floats."""
    if isinstance(value, bool):
        raise PricingError("boolean is not a valid numeric value")
    if isinstance(value, float):
        raise PricingError("float values are not accepted; pass a string or Decimal")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise PricingError(f"invalid decimal value: {value!r}") from exc
    if not result.is_finite():
        raise PricingError(f"value must be finite: {value!r}")
    return result


def round_money(value: Decimal | int | str) -> Decimal:
    """Round to 2 decimal places, half away from zero (commercial rounding)."""
    return to_decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _check_percent(value: Decimal, name: str) -> Decimal:
    if value < 0 or value > HUNDRED:
        raise PricingError(f"{name} must be between 0 and 100, got {value}")
    return value


@dataclass(frozen=True)
class LineInput:
    """Inputs for a single quotation line."""

    quantity: Decimal
    unit_price: Decimal
    discount_percent: Decimal = Decimal("0")
    discount_amount: Decimal | None = None
    vat_exempt: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantity", to_decimal(self.quantity))
        object.__setattr__(self, "unit_price", to_decimal(self.unit_price))
        object.__setattr__(self, "discount_percent", to_decimal(self.discount_percent))
        if self.discount_amount is not None:
            object.__setattr__(self, "discount_amount", to_decimal(self.discount_amount))
        if self.quantity <= 0:
            raise PricingError(f"quantity must be greater than 0, got {self.quantity}")
        if self.unit_price < 0:
            raise PricingError(f"unit_price must not be negative, got {self.unit_price}")
        _check_percent(self.discount_percent, "discount_percent")
        if self.discount_amount is not None:
            if self.discount_amount < 0:
                raise PricingError("discount_amount must not be negative")
            if self.discount_percent != 0:
                raise PricingError("use either discount_percent or discount_amount, not both")


@dataclass(frozen=True)
class LineResult:
    """Computed amounts for a single quotation line."""

    gross: Decimal
    line_discount: Decimal
    quotation_discount: Decimal
    discount: Decimal
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    total: Decimal


@dataclass(frozen=True)
class QuotationTotals:
    """Computed lines and totals for a quotation."""

    lines: tuple[LineResult, ...]
    subtotal: Decimal
    discount_total: Decimal
    net_total: Decimal
    vat_total: Decimal
    grand_total: Decimal
    vat_rate: Decimal


def calculate_line(
    line: LineInput,
    vat_rate: Decimal | int | str = DEFAULT_VAT_RATE,
    quotation_discount_percent: Decimal | int | str = Decimal("0"),
) -> LineResult:
    """Price a single line, including its VAT."""
    rate = _check_percent(to_decimal(vat_rate), "vat_rate")
    quote_pct = _check_percent(to_decimal(quotation_discount_percent), "quotation_discount_percent")
    gross = round_money(line.quantity * line.unit_price)
    if line.discount_amount is not None:
        line_discount = round_money(line.discount_amount)
    else:
        line_discount = round_money(gross * line.discount_percent / HUNDRED)
    if line_discount > gross:
        raise PricingError(f"discount {line_discount} exceeds line gross amount {gross}")
    after_line = gross - line_discount
    quotation_discount = round_money(after_line * quote_pct / HUNDRED)
    discount = line_discount + quotation_discount
    net = gross - discount
    effective_rate = Decimal("0") if line.vat_exempt else rate
    vat = round_money(net * effective_rate / HUNDRED)
    return LineResult(
        gross=gross,
        line_discount=line_discount,
        quotation_discount=quotation_discount,
        discount=discount,
        net=net,
        vat_rate=effective_rate,
        vat=vat,
        total=net + vat,
    )


def calculate_quotation(
    lines: Iterable[LineInput],
    vat_rate: Decimal | int | str = DEFAULT_VAT_RATE,
    quotation_discount_percent: Decimal | int | str = Decimal("0"),
) -> QuotationTotals:
    """Price all lines and sum the rounded line amounts into quotation totals."""
    rate = _check_percent(to_decimal(vat_rate), "vat_rate")
    quote_pct = _check_percent(to_decimal(quotation_discount_percent), "quotation_discount_percent")
    results = tuple(calculate_line(line, rate, quote_pct) for line in lines)
    if not results:
        raise PricingError("a quotation needs at least one line item")
    zero = Decimal("0.00")
    subtotal = sum((r.gross for r in results), zero)
    discount_total = sum((r.discount for r in results), zero)
    net_total = sum((r.net for r in results), zero)
    vat_total = sum((r.vat for r in results), zero)
    return QuotationTotals(
        lines=results,
        subtotal=subtotal,
        discount_total=discount_total,
        net_total=net_total,
        vat_total=vat_total,
        grand_total=net_total + vat_total,
        vat_rate=rate,
    )
