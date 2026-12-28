from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from quoteflow.app import create_app
from quoteflow.repository import InMemoryQuotationRepository, SQLiteQuotationRepository

D = Decimal

PAYLOAD = {
    "customer": {
        "name": "Asha Rao",
        "company": "Example Trading LLC",
        "email": "asha@example.com",
    },
    "items": [
        {"description": "Website design", "quantity": 2, "unit_price": 1500},
        {
            "description": "Hosting (1 year)",
            "quantity": 1,
            "unit_price": "499.99",
            "discount_percent": 10,
        },
    ],
}


def make_client(repo=None) -> TestClient:
    return TestClient(create_app(repo or InMemoryQuotationRepository()))


def test_healthz():
    assert make_client().get("/healthz").json() == {"status": "ok"}


def test_create_quotation_calculates_vat():
    response = make_client().post("/quotations", json=PAYLOAD)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["number"] == "QF-0001"
    assert D(body["vat_rate"]) == D("5")
    assert body["currency"] == "AED"
    assert body["customer"]["company"] == "Example Trading LLC"
    first, second = body["items"]
    assert D(first["net"]) == D("3000.00")
    assert D(first["vat"]) == D("150.00")
    assert D(second["discount"]) == D("50.00")
    assert D(second["net"]) == D("449.99")
    assert D(second["vat"]) == D("22.50")
    totals = body["totals"]
    assert D(totals["subtotal"]) == D("3499.99")
    assert D(totals["discount_total"]) == D("50.00")
    assert D(totals["net_total"]) == D("3449.99")
    assert D(totals["vat_total"]) == D("172.50")
    assert D(totals["grand_total"]) == D("3622.49")


def test_get_quotation_and_history():
    client = make_client()
    created = client.post("/quotations", json=PAYLOAD).json()
    second = client.post("/quotations", json=PAYLOAD).json()
    assert second["number"] == "QF-0002"
    fetched = client.get(f"/quotations/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created
    listing = client.get("/quotations").json()
    assert [q["number"] for q in listing] == ["QF-0002", "QF-0001"]
    assert len(client.get("/quotations", params={"limit": 1}).json()) == 1


def test_get_missing_quotation_returns_404():
    response = make_client().get("/quotations/does-not-exist")
    assert response.status_code == 404


def test_custom_vat_rate_and_quotation_discount():
    payload = {
        **PAYLOAD,
        "vat_rate": 0,
        "discount_percent": 50,
        "currency": "USD",
        "valid_until": "2027-01-31",
    }
    body = make_client().post("/quotations", json=payload).json()
    assert body["currency"] == "USD"
    assert body["valid_until"] == "2027-01-31"
    assert D(body["totals"]["vat_total"]) == D("0.00")
    assert D(body["totals"]["net_total"]) == D(
        "1724.99"
    )  # 1500.00 + (449.99 - 225.00), rounded per line


def test_float_json_numbers_keep_decimal_value():
    payload = {
        "customer": {"name": "Test"},
        "items": [{"description": "Item", "quantity": 3, "unit_price": 0.335}],
    }
    body = make_client().post("/quotations", json=payload).json()
    assert D(body["items"][0]["gross"]) == D("1.01")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(items=[]),
        lambda p: p["items"][0].update(quantity=0),
        lambda p: p["items"][0].update(unit_price=-1),
        lambda p: p.update(vat_rate=120),
        lambda p: p.update(discount_percent=-5),
        lambda p: p["customer"].update(name=""),
        lambda p: p["customer"].update(email="not-an-email"),
        lambda p: p.update(currency="dirham"),
        lambda p: p["items"][0].update(discount_percent=5, discount_amount=1),
        lambda p: p.update(unexpected="field"),
    ],
)
def test_invalid_payloads_return_422(mutate):
    import copy

    payload = copy.deepcopy(PAYLOAD)
    mutate(payload)
    assert make_client().post("/quotations", json=payload).status_code == 422


def test_discount_exceeding_line_returns_422():
    payload = {
        "customer": {"name": "Test"},
        "items": [{"description": "Item", "quantity": 1, "unit_price": 10, "discount_amount": 11}],
    }
    response = make_client().post("/quotations", json=payload)
    assert response.status_code == 422
    assert "exceeds" in response.json()["detail"]


def test_sqlite_repository_persists_across_app_instances(tmp_path):
    db = str(tmp_path / "quoteflow.db")
    created = make_client(SQLiteQuotationRepository(db)).post("/quotations", json=PAYLOAD).json()
    reopened = make_client(SQLiteQuotationRepository(db))
    fetched = reopened.get(f"/quotations/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created
    second = reopened.post("/quotations", json=PAYLOAD).json()
    assert second["number"] == "QF-0002"
    assert len(reopened.get("/quotations").json()) == 2


def test_repository_selected_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_DB", str(tmp_path / "env.db"))
    client = TestClient(create_app())
    assert client.post("/quotations", json=PAYLOAD).status_code == 201
    assert (tmp_path / "env.db").exists()
