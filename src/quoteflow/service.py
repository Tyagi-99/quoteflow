"""Build stored quotations from validated input using the pricing module."""

from __future__ import annotations

from uuid import uuid4

from quoteflow.models import (
    LineItemOut,
    Quotation,
    QuotationCreate,
    QuotationTotalsOut,
    utcnow,
)
from quoteflow.pricing import LineInput, calculate_quotation
from quoteflow.repository import CustomerNotFoundError, QuotationRepository


def create_quotation(payload: QuotationCreate, repo: QuotationRepository) -> Quotation:
    customer = payload.customer
    if payload.customer_id is not None:
        saved = repo.get_customer(payload.customer_id)
        if saved is None:
            raise CustomerNotFoundError(payload.customer_id)
        customer = saved.details()
    if customer is None:
        raise ValueError("provide exactly one of customer or customer_id")
    priced = calculate_quotation(
        [
            LineInput(
                quantity=item.quantity,
                unit_price=item.unit_price,
                discount_percent=item.discount_percent,
                discount_amount=item.discount_amount,
                vat_exempt=item.vat_exempt,
            )
            for item in payload.items
        ],
        vat_rate=payload.vat_rate,
        quotation_discount_percent=payload.discount_percent,
    )
    items = [
        LineItemOut(
            description=item.description,
            quantity=item.quantity,
            unit_price=item.unit_price,
            discount_percent=item.discount_percent,
            vat_exempt=item.vat_exempt,
            gross=result.gross,
            line_discount=result.line_discount,
            quotation_discount=result.quotation_discount,
            discount=result.discount,
            net=result.net,
            vat_rate=result.vat_rate,
            vat=result.vat,
            total=result.total,
        )
        for item, result in zip(payload.items, priced.lines, strict=True)
    ]
    quotation = Quotation(
        id=uuid4().hex,
        number=repo.next_number(),
        created_at=utcnow(),
        customer=customer,
        customer_id=payload.customer_id,
        items=items,
        vat_rate=payload.vat_rate,
        discount_percent=payload.discount_percent,
        currency=payload.currency,
        valid_until=payload.valid_until,
        notes=payload.notes,
        totals=QuotationTotalsOut(
            subtotal=priced.subtotal,
            discount_total=priced.discount_total,
            net_total=priced.net_total,
            vat_total=priced.vat_total,
            grand_total=priced.grand_total,
        ),
    )
    return repo.add(quotation)
