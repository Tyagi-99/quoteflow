"""Quotation storage behind a small interface.

``InMemoryQuotationRepository`` and ``SQLiteQuotationRepository`` implement the
same :class:`QuotationRepository` protocol as the PostgreSQL implementation in
:mod:`quoteflow.postgres`.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Protocol

from quoteflow.models import CustomerRecord, Quotation


class QuotationRepository(Protocol):
    """Storage operations the API depends on."""

    def next_number(self) -> str: ...

    def add(self, quotation: Quotation) -> Quotation: ...

    def get(self, quotation_id: str) -> Quotation | None: ...

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]: ...

    def add_customer(self, customer: CustomerRecord) -> CustomerRecord: ...

    def get_customer(self, customer_id: str) -> CustomerRecord | None: ...

    def list_customers(self, limit: int = 50, offset: int = 0) -> list[CustomerRecord]: ...

    def list_customer_quotations(
        self, customer_id: str, limit: int = 50, offset: int = 0
    ) -> list[Quotation]: ...


class CustomerNotFoundError(LookupError):
    """The requested saved customer does not exist."""


def format_number(sequence: int) -> str:
    """Human-readable quotation number, e.g. ``QF-0001``."""
    return f"QF-{sequence:04d}"


class InMemoryQuotationRepository:
    """Process-local storage; data is lost when the process stops."""

    def __init__(self) -> None:
        self._items: dict[str, Quotation] = {}
        self._customers: dict[str, CustomerRecord] = {}
        self._sequence = 0
        self._lock = threading.Lock()

    def next_number(self) -> str:
        with self._lock:
            self._sequence += 1
            return format_number(self._sequence)

    def add(self, quotation: Quotation) -> Quotation:
        with self._lock:
            if quotation.customer_id is not None and quotation.customer_id not in self._customers:
                raise CustomerNotFoundError(quotation.customer_id)
            self._items[quotation.id] = quotation
        return quotation

    def get(self, quotation_id: str) -> Quotation | None:
        return self._items.get(quotation_id)

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]:
        ordered = sorted(self._items.values(), key=lambda q: q.created_at, reverse=True)
        return ordered[offset : offset + limit]

    def add_customer(self, customer: CustomerRecord) -> CustomerRecord:
        with self._lock:
            if customer.id in self._customers:
                raise ValueError(f"customer already exists: {customer.id}")
            self._customers[customer.id] = customer
        return customer

    def get_customer(self, customer_id: str) -> CustomerRecord | None:
        with self._lock:
            return self._customers.get(customer_id)

    def list_customers(self, limit: int = 50, offset: int = 0) -> list[CustomerRecord]:
        with self._lock:
            return list(self._customers.values())[offset : offset + limit]

    def list_customer_quotations(
        self, customer_id: str, limit: int = 50, offset: int = 0
    ) -> list[Quotation]:
        with self._lock:
            ordered = sorted(
                (q for q in self._items.values() if q.customer_id == customer_id),
                key=lambda q: q.created_at,
                reverse=True,
            )
            return ordered[offset : offset + limit]


class SQLiteQuotationRepository:
    """SQLite-backed storage; quotations are stored as JSON documents."""

    def __init__(self, path: str = "quoteflow.db") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS quotations ("
                "id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, "
                "created_at TEXT NOT NULL, data TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS counters "
                "(name TEXT PRIMARY KEY, value INTEGER NOT NULL)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS customers ("
                "seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, "
                "data TEXT NOT NULL)"
            )
            # Separate link table preserves quotations tables from earlier versions.
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS customer_quotations ("
                "quotation_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS customer_quotations_customer "
                "ON customer_quotations (customer_id)"
            )

    def next_number(self) -> str:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO counters (name, value) VALUES ('quotation', 1) "
                "ON CONFLICT(name) DO UPDATE SET value = value + 1"
            )
            row = self._conn.execute(
                "SELECT value FROM counters WHERE name = 'quotation'"
            ).fetchone()
        return format_number(int(row[0]))

    def add(self, quotation: Quotation) -> Quotation:
        seq = int(quotation.number.split("-")[1])
        with self._lock, self._conn:
            if quotation.customer_id is not None:
                found = self._conn.execute(
                    "SELECT 1 FROM customers WHERE id = ?", (quotation.customer_id,)
                ).fetchone()
                if found is None:
                    raise CustomerNotFoundError(quotation.customer_id)
            self._conn.execute(
                "INSERT INTO quotations (id, seq, created_at, data) VALUES (?, ?, ?, ?)",
                (
                    quotation.id,
                    seq,
                    quotation.created_at.isoformat(),
                    quotation.model_dump_json(),
                ),
            )
            if quotation.customer_id is not None:
                self._conn.execute(
                    "INSERT INTO customer_quotations (quotation_id, customer_id) VALUES (?, ?)",
                    (quotation.id, quotation.customer_id),
                )
        return quotation

    def get(self, quotation_id: str) -> Quotation | None:
        row = self._conn.execute(
            "SELECT data FROM quotations WHERE id = ?", (quotation_id,)
        ).fetchone()
        return Quotation.model_validate_json(row[0]) if row else None

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]:
        rows = self._conn.execute(
            "SELECT data FROM quotations ORDER BY seq DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
        return [Quotation.model_validate_json(row[0]) for row in rows]

    def add_customer(self, customer: CustomerRecord) -> CustomerRecord:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO customers (id, data) VALUES (?, ?)",
                (customer.id, customer.model_dump_json()),
            )
        return customer

    def get_customer(self, customer_id: str) -> CustomerRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM customers WHERE id = ?", (customer_id,)
            ).fetchone()
        return CustomerRecord.model_validate_json(row[0]) if row else None

    def list_customers(self, limit: int = 50, offset: int = 0) -> list[CustomerRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM customers ORDER BY seq LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [CustomerRecord.model_validate_json(row[0]) for row in rows]

    def list_customer_quotations(
        self, customer_id: str, limit: int = 50, offset: int = 0
    ) -> list[Quotation]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT q.data FROM quotations q "
                "JOIN customer_quotations c ON c.quotation_id = q.id "
                "WHERE c.customer_id = ? ORDER BY q.seq DESC LIMIT ? OFFSET ?",
                (customer_id, limit, offset),
            ).fetchall()
        return [Quotation.model_validate_json(row[0]) for row in rows]
