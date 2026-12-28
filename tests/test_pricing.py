from decimal import Decimal

import pytest

from quoteflow.pricing import (
    LineInput,
    PricingError,
    calculate_line,
    calculate_quotation,
    round_money,
)

D = Decimal


def test_round_money_half_up():
    assert round_money("1.005") == D("1.01")
    assert round_money("1.004") == D("1.00")
    assert round_money("2.675") == D("2.68")  # would be 2.67 with binary floats
    assert round_money("0.125") == D("0.13")
    assert round_money(3) == D("3.00")


def test_round_money_rejects_floats_and_non_finite():
    with pytest.raises(PricingError):
        round_money(1.005)  # type: ignore[arg-type]
    with pytest.raises(PricingError):
        round_money("NaN")
    with pytest.raises(PricingError):
        round_money("abc")


def test_uae_vat_default_five_percent():
    result = calculate_line(LineInput(quantity="2", unit_price="150.00"))
    assert result.gross == D("300.00")
    assert result.net == D("300.00")
    assert result.vat_rate == D("5")
    assert result.vat == D("15.00")
    assert result.total == D("315.00")


def test_configurable_vat_rate():
    line = LineInput(quantity="1", unit_price="100")
    assert calculate_line(line, vat_rate="0").vat == D("0.00")
    assert calculate_line(line, vat_rate="15").vat == D("15.00")
    assert calculate_line(line, vat_rate=D("7.5")).vat == D("7.50")


def test_line_gross_rounds_half_up_before_vat():
    # 3 * 0.335 = 1.005 -> 1.01; VAT 5% of 1.01 = 0.0505 -> 0.05
    result = calculate_line(LineInput(quantity="3", unit_price="0.335"))
    assert result.gross == D("1.01")
    assert result.vat == D("0.05")
    assert result.total == D("1.06")


def test_vat_rounding_half_up_on_exact_half():
    # 0.10 * 5% = 0.005 -> 0.01
    result = calculate_line(LineInput(quantity="1", unit_price="0.10"))
    assert result.vat == D("0.01")
    # 0.30 * 5% = 0.015 -> 0.02
    assert calculate_line(LineInput(quantity="1", unit_price="0.30")).vat == D("0.02")
    # 0.29 * 5% = 0.0145 -> 0.01
    assert calculate_line(LineInput(quantity="1", unit_price="0.29")).vat == D("0.01")


def test_fractional_quantity():
    result = calculate_line(LineInput(quantity="1.5", unit_price="33.33"))
    assert result.gross == D("50.00")  # 49.995 -> 50.00
    assert result.vat == D("2.50")


def test_percent_discount_applied_before_vat():
    result = calculate_line(LineInput(quantity="2", unit_price="100", discount_percent="10"))
    assert result.gross == D("200.00")
    assert result.line_discount == D("20.00")
    assert result.net == D("180.00")
    assert result.vat == D("9.00")
    assert result.total == D("189.00")


def test_fixed_discount_amount():
    result = calculate_line(LineInput(quantity="1", unit_price="99.99", discount_amount="9.995"))
    assert result.discount == D("10.00")
    assert result.net == D("89.99")
    assert result.vat == D("4.50")  # 4.4995 -> 4.50


def test_hundred_percent_discount_gives_zero_vat():
    result = calculate_line(LineInput(quantity="4", unit_price="25", discount_percent="100"))
    assert result.net == D("0.00")
    assert result.vat == D("0.00")
    assert result.total == D("0.00")


def test_vat_exempt_line():
    result = calculate_line(LineInput(quantity="1", unit_price="80", vat_exempt=True))
    assert result.vat == D("0.00")
    assert result.vat_rate == D("0")
    assert result.total == D("80.00")


def test_quotation_discount_applies_after_line_discount():
    result = calculate_line(
        LineInput(quantity="2", unit_price="100", discount_percent="10"),
        quotation_discount_percent="5",
    )
    assert result.line_discount == D("20.00")
    assert result.quotation_discount == D("9.00")
    assert result.discount == D("29.00")
    assert result.net == D("171.00")
    assert result.vat == D("8.55")


def test_totals_are_sums_of_rounded_lines():
    lines = [LineInput(quantity="1", unit_price="0.10") for _ in range(3)]
    totals = calculate_quotation(lines)
    # each line VAT rounds 0.005 -> 0.01, so total VAT is 0.03 (not 0.02)
    assert [line.vat for line in totals.lines] == [D("0.01")] * 3
    assert totals.vat_total == D("0.03")
    assert totals.subtotal == D("0.30")
    assert totals.grand_total == D("0.33")
    assert sum(line.total for line in totals.lines) == totals.grand_total


def test_mixed_quotation_with_exempt_and_discounts():
    totals = calculate_quotation(
        [
            LineInput(quantity="2", unit_price="100", discount_percent="10"),
            LineInput(quantity="1", unit_price="50", vat_exempt=True),
            LineInput(quantity="3", unit_price="19.99"),
        ],
        quotation_discount_percent="5",
    )
    assert totals.subtotal == D("309.97")
    assert totals.discount_total == D("34.50")
    assert totals.net_total == D("275.47")
    assert totals.vat_total == D("11.40")  # 8.55 + 0 + 2.85
    assert totals.grand_total == D("286.87")
    assert totals.net_total + totals.vat_total == totals.grand_total
    assert totals.subtotal - totals.discount_total == totals.net_total


@pytest.mark.parametrize(
    "kwargs",
    [
        {"quantity": "0", "unit_price": "1"},
        {"quantity": "-1", "unit_price": "1"},
        {"quantity": "1", "unit_price": "-0.01"},
        {"quantity": "1", "unit_price": "1", "discount_percent": "101"},
        {"quantity": "1", "unit_price": "1", "discount_percent": "-1"},
        {"quantity": "1", "unit_price": "1", "discount_amount": "-1"},
        {"quantity": "1", "unit_price": "1", "discount_percent": "5", "discount_amount": "1"},
    ],
)
def test_invalid_line_inputs(kwargs):
    with pytest.raises(PricingError):
        LineInput(**kwargs)


def test_fixed_discount_cannot_exceed_gross():
    with pytest.raises(PricingError):
        calculate_line(LineInput(quantity="1", unit_price="10", discount_amount="10.01"))


@pytest.mark.parametrize("rate", ["-1", "100.01"])
def test_invalid_vat_rate(rate):
    with pytest.raises(PricingError):
        calculate_line(LineInput(quantity="1", unit_price="10"), vat_rate=rate)


def test_invalid_quotation_discount():
    with pytest.raises(PricingError):
        calculate_quotation(
            [LineInput(quantity="1", unit_price="10")], quotation_discount_percent="150"
        )


def test_empty_quotation_rejected():
    with pytest.raises(PricingError):
        calculate_quotation([])


def test_zero_price_line():
    result = calculate_line(LineInput(quantity="5", unit_price="0"))
    assert result.total == D("0.00")
