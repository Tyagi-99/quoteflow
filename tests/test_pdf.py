from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from quoteflow.app import create_app
from quoteflow.models import QuotationCreate
from quoteflow.pdf import render_quotation_pdf
from quoteflow.repository import InMemoryQuotationRepository, SQLiteQuotationRepository
from quoteflow.service import create_quotation

PAYLOAD = {
    "customer": {
        "name": "Asha Rao",
        "company": "Example Trading LLC",
        "email": "asha@example.com",
        "phone": "+971 50 000 0000",
        "address": "Office 12\nDubai",
        "tax_registration_number": "100000000000003",
    },
    "items": [
        {"description": "Website design", "quantity": 2, "unit_price": 1500},
        {
            "description": "Hosting (1 year)",
            "quantity": 1,
            "unit_price": "499.99",
            "discount_percent": 10,
        },
        {
            "description": "Workshop",
            "quantity": "1.5",
            "unit_price": "100",
            "vat_exempt": True,
        },
    ],
    "discount_percent": 10,
    "valid_until": "2027-01-31",
    "notes": "Payment within 14 days.\nThank you.",
}


@pytest.fixture(autouse=True)
def clear_brand(monkeypatch):
    monkeypatch.delenv("QUOTEFLOW_BRAND_NAME", raising=False)


def make_client(repo=None) -> TestClient:
    return TestClient(create_app(repo or InMemoryQuotationRepository()))


def normalized(text: str) -> str:
    return " ".join(text.split())


def pdf_text(content: bytes) -> str:
    reader = PdfReader(BytesIO(content))
    return normalized("\n".join(page.extract_text() for page in reader.pages))


def test_pdf_endpoint_contains_quotation_details_and_totals():
    client = make_client()
    created = client.post("/quotations", json=PAYLOAD).json()

    response = client.get(f"/quotations/{created['id']}/pdf")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="quotation-QF-0001.pdf"'
    assert response.content.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) == 1
    assert reader.metadata.title == "Quotation QF-0001"
    text = pdf_text(response.content)
    for expected in (
        "QuoteFlow",
        "QUOTATION",
        "Quotation no.: QF-0001",
        "Asha Rao",
        "Example Trading LLC",
        "asha@example.com",
        "+971 50 000 0000",
        "Office 12",
        "Dubai",
        "100000000000003",
        f"Date: {created['created_at'][:10]}",
        "Valid until: 2027-01-31",
        "Website design",
        "Hosting (1 year)",
        "Workshop",
        "Payment within 14 days.",
        "Thank you.",
        "Page 1",
    ):
        assert expected in text

    # Line 1: 3000.00 -> 10% quotation discount -> 2700.00 + VAT 135.00 = 2835.00
    assert "Website design 2 1,500.00 300.00 2,700.00 135.00 VAT 5% 2,835.00" in text
    # Line 2: 499.99 -> 50.00 line discount -> 449.99 -> 45.00 -> 404.99 + VAT 20.25
    assert "Hosting (1 year) 1 499.99 95.00 404.99 20.25 VAT 5% 425.24" in text
    # Line 3: 150.00 -> 15.00 -> 135.00, VAT-exempt
    assert "Workshop 1.5 100.00 15.00 135.00 0.00 Exempt 135.00" in text

    assert "Subtotal AED 3,649.99" in text
    assert "Line discounts -AED 50.00" in text
    assert "Quotation discount (10%) -AED 360.00" in text
    assert "Total discount AED 410.00" in text
    assert "Total excluding VAT AED 3,239.99" in text
    assert "VAT AED 155.25" in text
    assert "Grand total AED 3,395.24" in text


def test_pdf_missing_quotation_returns_404():
    response = make_client().get("/quotations/does-not-exist/pdf")
    assert response.status_code == 404
    assert response.json() == {"detail": "quotation not found"}
    assert response.headers["content-type"] == "application/json"


def test_pdf_uses_configured_brand(monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_BRAND_NAME", "  Softwavix & Partners  ")
    client = make_client()
    created = client.post("/quotations", json=PAYLOAD).json()
    response = client.get(f"/quotations/{created['id']}/pdf")
    assert response.status_code == 200
    assert "Softwavix & Partners" in pdf_text(response.content)
    assert PdfReader(BytesIO(response.content)).metadata.author == "Softwavix & Partners"


def test_pdf_blank_brand_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_BRAND_NAME", "   ")
    client = make_client()
    created = client.post("/quotations", json=PAYLOAD).json()
    response = client.get(f"/quotations/{created['id']}/pdf")
    assert PdfReader(BytesIO(response.content)).metadata.author == "QuoteFlow"


def test_pdf_renders_markup_characters_as_literal_text():
    payload = {
        "customer": {"name": "<b>Ali & Sons</b>"},
        "items": [
            {
                "description": '<img src="x"/> Cable < 5m & > 2m',
                "quantity": 1,
                "unit_price": "0.335",
            }
        ],
        "notes": "</para><para>unclosed <b>",
        "currency": "USD",
        "vat_rate": 0,
    }
    client = make_client()
    created = client.post("/quotations", json=payload).json()
    response = client.get(f"/quotations/{created['id']}/pdf")
    assert response.status_code == 200, response.text
    text = pdf_text(response.content)
    assert "<b>Ali & Sons</b>" in text
    assert '<img src="x"/> Cable < 5m & > 2m' in text
    assert "</para><para>unclosed <b>" in text
    assert "0.335" in text
    assert "Subtotal USD 0.34" in text
    assert "VAT USD 0.00" in text
    assert "Grand total USD 0.34" in text
    assert "Valid until" not in text
    assert "Line discounts" not in text


def test_pdf_paginates_long_quotations():
    payload = {
        "customer": {"name": "Long quotation customer", "address": "A" * 500},
        "items": [
            {"description": f"Service item {index:03d}", "quantity": 1, "unit_price": 10}
            for index in range(1, 81)
        ]
        + [{"description": "W" * 500, "quantity": 1, "unit_price": 10}],
        "notes": "Long note. " * 180,
    }
    quotation = create_quotation(
        QuotationCreate.model_validate(payload), InMemoryQuotationRepository()
    )
    content = render_quotation_pdf(quotation)
    reader = PdfReader(BytesIO(content))
    assert len(reader.pages) > 1
    text = pdf_text(content)
    for index in range(1, 81):
        assert f"Service item {index:03d}" in text
    # Every page containing line items repeats the table headings.
    for number, page in enumerate(reader.pages, start=1):
        page_text = normalized(page.extract_text())
        assert f"Page {number}" in page_text
        if "Service item" in page_text:
            assert "Description" in page_text
    assert "Subtotal AED 810.00" in text
    assert "Total discount AED 0.00" in text
    assert "VAT AED 40.50" in text
    assert "Grand total AED 850.50" in text


def test_pdf_from_persisted_sqlite_quotation(tmp_path):
    db = str(tmp_path / "quoteflow.db")
    created = make_client(SQLiteQuotationRepository(db)).post("/quotations", json=PAYLOAD).json()
    reopened = make_client(SQLiteQuotationRepository(db))
    response = reopened.get(f"/quotations/{created['id']}/pdf")
    assert response.status_code == 200
    text = pdf_text(response.content)
    assert created["number"] in text
    assert "Grand total AED 3,395.24" in text
    assert reopened.get(f"/quotations/{created['id']}").json() == created
