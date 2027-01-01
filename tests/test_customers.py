"""Customer and quotation-history tests shared by all storage backends."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import quote
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from quoteflow.app import build_repository, create_app
from quoteflow.models import CustomerRecord, Quotation, QuotationCreate, utcnow
from quoteflow.repository import (
    CustomerNotFoundError,
    InMemoryQuotationRepository,
    SQLiteQuotationRepository,
)
from quoteflow.service import create_quotation

CUSTOMER = {
    "name": "Asha Rao",
    "company": "Example Trading LLC",
    "email": "asha@example.com",
    "phone": "+971 50 000 0000",
    "address": "Office 12\nDubai",
    "tax_registration_number": "100000000000003",
}
ITEMS = [{"description": "Website design", "quantity": "1.5", "unit_price": "499.99"}]


@pytest.fixture
def postgres_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration tests")
    schema = "quoteflow_test_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            separator = "&" if "?" in url else "?"
            yield f"{url}{separator}options=-csearch_path%3D{schema}"
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture(params=["memory", "sqlite"])
def repo(request, tmp_path):
    if request.param == "memory":
        return InMemoryQuotationRepository()
    return SQLiteQuotationRepository(str(tmp_path / "customers.db"))


def new_customer(client, **overrides):
    response = client.post("/customers", json={**CUSTOMER, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


def check_customers(repo):
    client = TestClient(create_app(repo))
    assert client.get("/customers").json() == []
    first = new_customer(client)
    second = new_customer(client, name="Second Customer")
    third = new_customer(client, name="Third Customer")
    assert len({first["id"], second["id"], third["id"]}) == 3
    assert {key: first[key] for key in CUSTOMER} == CUSTOMER
    assert first["created_at"]
    assert client.get(f"/customers/{first['id']}").json() == first
    assert client.get("/customers").json() == [first, second, third]
    assert client.get("/customers", params={"limit": 1, "offset": 1}).json() == [second]
    assert client.get(f"/customers/{first['id']}/quotations").json() == []


def check_history(repo):
    client = TestClient(create_app(repo))
    first = new_customer(client)
    other = new_customer(client, name="Other Customer")

    def quote(customer_id):
        response = client.post("/quotations", json={"customer_id": customer_id, "items": ITEMS})
        assert response.status_code == 201, response.text
        return response.json()

    a = quote(first["id"])
    b = quote(other["id"])
    inline_response = client.post("/quotations", json={"customer": CUSTOMER, "items": ITEMS})
    assert inline_response.status_code == 201
    inline = inline_response.json()
    c = quote(first["id"])

    assert a["customer"] == CUSTOMER
    assert a["customer_id"] == first["id"]
    assert inline["customer_id"] is None
    assert [q["number"] for q in (a, b, inline, c)] == [
        "QF-0001",
        "QF-0002",
        "QF-0003",
        "QF-0004",
    ]
    # 1.5 * 499.99 = 749.985, rounded half-up to 749.99; VAT 5% = 37.4995 -> 37.50.
    assert Decimal(a["totals"]["net_total"]) == Decimal("749.99")
    assert Decimal(a["totals"]["vat_total"]) == Decimal("37.50")
    assert Decimal(a["totals"]["grand_total"]) == Decimal("787.49")

    history = f"/customers/{first['id']}/quotations"
    assert client.get(history).json() == [c, a]
    assert client.get(f"/customers/{other['id']}/quotations").json() == [b]
    assert client.get(history, params={"limit": 1, "offset": 1}).json() == [a]
    assert client.get(f"/quotations/{a['id']}").json() == a
    assert client.get("/quotations").json() == [c, inline, b, a]
    assert len(client.get("/customers").json()) == 2
    pdf = client.get(f"/quotations/{a['id']}/pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF-")


def check_errors(repo):
    client = TestClient(create_app(repo))
    customer = new_customer(client)
    assert client.get("/customers/missing").status_code == 404
    assert client.get("/customers/missing/quotations").status_code == 404
    missing = client.post("/quotations", json={"customer_id": "missing", "items": ITEMS})
    assert missing.status_code == 404
    assert missing.json()["detail"] == "customer not found"

    for extra in (
        {},
        {"customer": CUSTOMER, "customer_id": customer["id"]},
        {"customer_id": ""},
    ):
        assert client.post("/quotations", json={"items": ITEMS, **extra}).status_code == 422

    for invalid in (
        {},
        {"name": " "},
        {"name": "Bad email", "email": "invalid"},
        {"name": "Unknown", "unexpected": True},
        {"name": "Bad\x00text"},
    ):
        assert client.post("/customers", json=invalid).status_code == 422

    for path in ("/customers", f"/customers/{customer['id']}/quotations"):
        for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
            assert client.get(path, params=params).status_code == 422

    # Failed requests must not consume quotation numbers.
    created = client.post("/quotations", json={"customer_id": customer["id"], "items": ITEMS})
    assert created.status_code == 201
    assert created.json()["number"] == "QF-0001"

    orphan = Quotation.model_validate_json(
        json.dumps(
            {**created.json(), "id": uuid4().hex, "number": "QF-0002", "customer_id": "missing"}
        )
    )
    with pytest.raises(CustomerNotFoundError):
        repo.add(orphan)
    assert repo.get(orphan.id) is None


def check_persistence(url, monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_DATABASE_URL", url)
    # QUOTEFLOW_DATABASE_URL takes precedence over the legacy setting.
    monkeypatch.setenv("QUOTEFLOW_DB", "/nonexistent-directory/quoteflow.db")
    client = TestClient(create_app())
    customer = new_customer(client)
    response = client.post("/quotations", json={"customer_id": customer["id"], "items": ITEMS})
    assert response.status_code == 201, response.text
    quotation = response.json()

    reopened = TestClient(create_app())
    assert reopened.get("/customers").json() == [customer]
    assert reopened.get(f"/customers/{customer['id']}").json() == customer
    assert reopened.get(f"/customers/{customer['id']}/quotations").json() == [quotation]
    assert reopened.get(f"/quotations/{quotation['id']}").json() == quotation
    second = reopened.post("/quotations", json={"customer_id": customer["id"], "items": ITEMS})
    assert second.json()["number"] == "QF-0002"


def test_customers_create_list_get(repo):
    check_customers(repo)


def test_customer_quotation_history(repo):
    check_history(repo)


def test_customer_validation_and_missing_records(repo):
    check_errors(repo)


def test_sqlite_database_url_persistence(tmp_path, monkeypatch):
    url = "sqlite:///" + quote(str(tmp_path / "with space.db"))
    check_persistence(url, monkeypatch)
    assert (tmp_path / "with space.db").exists()


def test_memory_database_url(monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_DATABASE_URL", "memory://")
    assert isinstance(build_repository(), InMemoryQuotationRepository)


@pytest.mark.parametrize(
    "url",
    ["mysql://user:secret-password@localhost/db", "not-a-url", "sqlite:///", "sqlite:///x?a=1"],
)
def test_unsupported_database_urls_do_not_expose_credentials(url, monkeypatch):
    monkeypatch.setenv("QUOTEFLOW_DATABASE_URL", url)
    with pytest.raises(ValueError) as error:
        build_repository()
    assert "secret-password" not in str(error.value)


def test_sqlite_opens_database_from_previous_version(tmp_path):
    original = create_quotation(
        QuotationCreate(customer=CUSTOMER, items=ITEMS), InMemoryQuotationRepository()
    )
    legacy = json.loads(original.model_dump_json())
    del legacy["customer_id"]
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE quotations (id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, "
            "created_at TEXT NOT NULL, data TEXT NOT NULL)"
        )
        conn.execute("CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL)")
        conn.execute(
            "INSERT INTO quotations VALUES (?, ?, ?, ?)",
            (original.id, 1, original.created_at.isoformat(), json.dumps(legacy)),
        )
        conn.execute("INSERT INTO counters VALUES ('quotation', 1)")
    conn.close()

    client = TestClient(create_app(SQLiteQuotationRepository(str(path))))
    old = client.get(f"/quotations/{original.id}")
    assert old.status_code == 200
    assert old.json()["customer_id"] is None
    customer = new_customer(client)
    linked = client.post("/quotations", json={"customer_id": customer["id"], "items": ITEMS})
    assert linked.status_code == 201
    assert linked.json()["number"] == "QF-0002"
    assert client.get(f"/customers/{customer['id']}/quotations").json() == [linked.json()]


def test_postgres_customers_create_list_get(postgres_url):
    from quoteflow.postgres import PostgresQuotationRepository

    check_customers(PostgresQuotationRepository(postgres_url))


def test_postgres_customer_quotation_history(postgres_url):
    from quoteflow.postgres import PostgresQuotationRepository

    check_history(PostgresQuotationRepository(postgres_url))


def test_postgres_validation_and_missing_records(postgres_url):
    from quoteflow.postgres import PostgresQuotationRepository

    check_errors(PostgresQuotationRepository(postgres_url))


def test_postgres_database_url_persistence(postgres_url, monkeypatch):
    check_persistence(postgres_url, monkeypatch)


@pytest.mark.parametrize("scheme", ["postgres", "postgresql+psycopg"])
def test_postgres_alternative_url_schemes(postgres_url, monkeypatch, scheme):
    from quoteflow.postgres import PostgresQuotationRepository

    monkeypatch.setenv("QUOTEFLOW_DATABASE_URL", scheme + "://" + postgres_url.partition("://")[2])
    assert isinstance(build_repository(), PostgresQuotationRepository)


def test_postgres_concurrent_writes(postgres_url):
    from quoteflow.postgres import PostgresQuotationRepository

    with ThreadPoolExecutor(max_workers=4) as pool:
        repositories = list(pool.map(PostgresQuotationRepository, [postgres_url] * 4))

        customer = CustomerRecord(id=uuid4().hex, created_at=utcnow(), **CUSTOMER)
        repositories[0].add_customer(customer)
        payload = QuotationCreate(customer_id=customer.id, items=ITEMS)

        def create(index):
            return create_quotation(payload, repositories[index % 4])

        quotations = list(pool.map(create, range(12)))

    assert sorted(q.number for q in quotations) == [f"QF-{n:04d}" for n in range(1, 13)]
    assert len(repositories[0].list_customer_quotations(customer.id)) == 12
