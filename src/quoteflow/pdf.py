"""Render stored quotations as branded PDF documents with ReportLab.

The renderer prints the amounts saved on the quotation and never recalculates
pricing. Text uses the standard Helvetica fonts (Latin characters).
"""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from quoteflow.models import Quotation

DEFAULT_BRAND_NAME = "QuoteFlow"

_BRAND = colors.HexColor("#12355B")
_ACCENT = colors.HexColor("#0E7490")
_TEXT = colors.HexColor("#1F2937")
_MUTED = colors.HexColor("#4B5563")
_LIGHT = colors.HexColor("#F1F5F9")
_BORDER = colors.HexColor("#CBD5E1")

_BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12, textColor=_TEXT)
_SMALL = ParagraphStyle("small", parent=_BODY, fontSize=8, leading=10.5)
_NUMERIC = ParagraphStyle("numeric", parent=_SMALL, alignment=2)
_HEADER_LEFT = ParagraphStyle(
    "header-left", parent=_SMALL, fontName="Helvetica-Bold", textColor=colors.white
)
_HEADER_RIGHT = ParagraphStyle("header-right", parent=_HEADER_LEFT, alignment=2)
_BRAND_STYLE = ParagraphStyle(
    "brand", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=colors.white
)
_TITLE = ParagraphStyle(
    "title",
    fontName="Helvetica-Bold",
    fontSize=14,
    leading=18,
    textColor=colors.white,
    alignment=2,
)
_SECTION = ParagraphStyle(
    "section", fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=_BRAND, spaceAfter=3
)
_TOTAL_LEFT = ParagraphStyle(
    "total-left",
    parent=_BODY,
    fontName="Helvetica-Bold",
    fontSize=11,
    leading=14,
    textColor=colors.white,
)
_TOTAL_RIGHT = ParagraphStyle("total-right", parent=_TOTAL_LEFT, alignment=2)
_SUMMARY_RIGHT = ParagraphStyle("summary-right", parent=_BODY, alignment=2)


def _escape(value: str) -> str:
    """Escape user text so ReportLab treats it as plain text, preserving line breaks."""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return escape(normalized).replace("\n", "<br/>")


def _p(value: str, style: ParagraphStyle = _BODY) -> Paragraph:
    return Paragraph(_escape(value), style)


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _number(value: Decimal) -> str:
    """Format a Decimal without exponent notation or insignificant trailing zeros."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _unit_price(value: Decimal) -> str:
    """Show at least two decimals, keeping any extra precision of the unit price."""
    text = _number(value)
    decimals = len(text.split(".")[1]) if "." in text else 0
    return f"{value:,.{max(2, decimals)}f}"


def render_quotation_pdf(quotation: Quotation, brand_name: str | None = None) -> bytes:
    """Return the quotation as an A4 PDF, paginated for any number of line items."""
    brand = (brand_name or "").strip() or DEFAULT_BRAND_NAME
    buffer = BytesIO()
    margin = 15 * mm
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=20 * mm,
        title=f"Quotation {quotation.number}",
        author=brand,
        creator="QuoteFlow",
    )
    width = A4[0] - 2 * margin

    header = Table(
        [[_p(brand, _BRAND_STYLE), _p("QUOTATION", _TITLE)]],
        colWidths=[width * 0.68, width * 0.32],
    )
    header.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _BRAND),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 14),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                ("LINEBELOW", (0, -1), (-1, -1), 3, _ACCENT),
            ]
        )
    )

    customer = quotation.customer
    customer_lines = [f"<b>{_escape(customer.name)}</b>"]
    for detail in (customer.company, customer.email, customer.phone, customer.address):
        if detail:
            customer_lines.append(_escape(detail))
    if customer.tax_registration_number:
        customer_lines.append(f"Tax registration no.: {_escape(customer.tax_registration_number)}")

    created = quotation.created_at
    if created.tzinfo is not None:
        created = created.astimezone(UTC)
    metadata_lines = [
        f"<b>Quotation no.: {_escape(quotation.number)}</b>",
        f"Date: {created.date().isoformat()}",
    ]
    if quotation.valid_until is not None:
        metadata_lines.append(f"Valid until: {quotation.valid_until.isoformat()}")
    metadata_lines.append(f"Currency: {_escape(quotation.currency)}")

    details = Table(
        [
            [_p("Prepared for", _SECTION), _p("Quotation details", _SECTION)],
            [
                Paragraph("<br/>".join(customer_lines), _BODY),
                Paragraph("<br/>".join(metadata_lines), _BODY),
            ],
        ],
        colWidths=[width * 0.6, width * 0.4],
        splitInRow=1,
    )
    details.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )

    headings = ["Description", "Qty", "Unit price", "Discount", "Net", "VAT", "Total"]
    rows: list[list[Paragraph]] = [
        [
            _p(heading, _HEADER_LEFT if index == 0 else _HEADER_RIGHT)
            for index, heading in enumerate(headings)
        ]
    ]
    for item in quotation.items:
        vat_label = "Exempt" if item.vat_exempt else f"VAT {_number(item.vat_rate)}%"
        rows.append(
            [
                _p(item.description, _SMALL),
                _p(_number(item.quantity), _NUMERIC),
                _p(_unit_price(item.unit_price), _NUMERIC),
                _p(_money(item.discount), _NUMERIC),
                _p(_money(item.net), _NUMERIC),
                Paragraph(f"{_money(item.vat)}<br/>{_escape(vat_label)}", _NUMERIC),
                _p(_money(item.total), _NUMERIC),
            ]
        )
    proportions = [0.30, 0.07, 0.13, 0.12, 0.13, 0.12, 0.13]
    items = LongTable(
        rows,
        colWidths=[width * proportion for proportion in proportions],
        repeatRows=1,
        splitInRow=1,
    )
    item_style: list[tuple] = [
        ("BACKGROUND", (0, 0), (-1, 0), _BRAND),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, _BORDER),
    ]
    for index in range(1, len(rows)):
        if index % 2 == 0:
            item_style.append(("BACKGROUND", (0, index), (-1, index), _LIGHT))
    items.setStyle(TableStyle(item_style))

    totals = quotation.totals
    line_discounts = sum((item.line_discount for item in quotation.items), Decimal("0.00"))
    quotation_discounts = sum(
        (item.quotation_discount for item in quotation.items), Decimal("0.00")
    )
    summary: list[tuple[str, Decimal]] = [("Subtotal", totals.subtotal)]
    if line_discounts:
        summary.append(("Line discounts", -line_discounts))
    if quotation.discount_percent:
        summary.append(
            (
                f"Quotation discount ({_number(quotation.discount_percent)}%)",
                -quotation_discounts if quotation_discounts else Decimal("0.00"),
            )
        )
    summary.extend(
        [
            ("Total discount", totals.discount_total),
            ("Total excluding VAT", totals.net_total),
            ("VAT", totals.vat_total),
        ]
    )
    currency = quotation.currency
    summary_rows = [
        [
            _p(label),
            _p(f"{'-' if value < 0 else ''}{currency} {_money(abs(value))}", _SUMMARY_RIGHT),
        ]
        for label, value in summary
    ]
    summary_rows.append(
        [
            _p("Grand total", _TOTAL_LEFT),
            _p(f"{currency} {_money(totals.grand_total)}", _TOTAL_RIGHT),
        ]
    )
    summary_width = width * 0.58
    summary_table = Table(
        summary_rows, colWidths=[summary_width * 0.52, summary_width * 0.48], hAlign="RIGHT"
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BACKGROUND", (0, -1), (-1, -1), _BRAND),
                (
                    "LINEABOVE",
                    (0, len(summary_rows) - 3),
                    (-1, len(summary_rows) - 3),
                    0.4,
                    _BORDER,
                ),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, -1), (-1, -1), 8),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 8),
            ]
        )
    )

    story = [
        header,
        Spacer(1, 7 * mm),
        details,
        Spacer(1, 7 * mm),
        _p(f"Line items (amounts in {currency})", _SECTION),
        items,
        Spacer(1, 6 * mm),
        KeepTogether([summary_table]),
    ]
    if quotation.notes:
        story.extend(
            [
                Spacer(1, 7 * mm),
                HRFlowable(width="100%", thickness=0.4, color=_BORDER, spaceAfter=6),
                _p("Notes", _SECTION),
                _p(quotation.notes),
            ]
        )

    def footer(canvas, document) -> None:
        canvas.saveState()
        canvas.setStrokeColor(_BORDER)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 14 * mm, A4[0] - margin, 14 * mm)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(_MUTED)
        canvas.drawString(margin, 9 * mm, f"Quotation {quotation.number}")
        canvas.drawRightString(A4[0] - margin, 9 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
