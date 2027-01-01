"""PostgreSQL storage for customers and quotations, using psycopg 3."""

from __future__ import annotations

import json
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from quoteflow.models import CustomerRecord, Quotation
from quoteflow.repository import CustomerNotFoundError, format_number

_SCHEMA_LOCK = 73190421
_MAX_BIGINT = 2**63 - 1


def _json(model: CustomerRecord | Quotation) -> Jsonb:
    # Dump through JSON so Decimal values remain exact strings.
    return Jsonb(json.loads(model.model_dump_json()))


def _quotation(data: object) -> Quotation:
    return Quotation.model_validate_json(json.dumps(data))


def _customer(data: object) -> CustomerRecord:
    return CustomerRecord.model_validate_json(json.dumps(data))


class PostgresQuotationRepository:
    """PostgreSQL storage; creates its tables on first use.

    Each operation opens and closes a connection, making the repository safe to
    use from multiple request threads.
    """

    def __init__(self, url: str) -> None:
        scheme, separator, rest = url.partition("://")
        if not separator or scheme not in {"postgresql", "postgres", "postgresql+psycopg"}:
            raise ValueError("expected a PostgreSQL database URL")
        self._url = "postgresql://" + rest
        with self._connect() as conn:
            # Serialize initialization when several processes start together.
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    seq BIGSERIAL UNIQUE,
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS counters (
                    name TEXT PRIMARY KEY,
                    value BIGINT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS quotations (
                    id TEXT PRIMARY KEY,
                    seq BIGINT NOT NULL UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL,
                    customer_id TEXT REFERENCES customers (id),
                    data JSONB NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS quotations_customer_seq
                ON quotations (customer_id, seq DESC)
                """
            )

    def _connect(self) -> psycopg.Connection[tuple[Any, ...]]:
        return psycopg.connect(self._url, connect_timeout=10)

    def next_number(self) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "INSERT INTO counters (name, value) VALUES ('quotation', 1) "
                "ON CONFLICT (name) DO UPDATE SET value = counters.value + 1 "
                "RETURNING value"
            ).fetchone()
        if row is None:
            raise RuntimeError("could not allocate a quotation number")
        return format_number(int(row[0]))

    def add(self, quotation: Quotation) -> Quotation:
        seq = int(quotation.number.split("-")[1])
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO quotations (id, seq, created_at, customer_id, data) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        quotation.id,
                        seq,
                        quotation.created_at,
                        quotation.customer_id,
                        _json(quotation),
                    ),
                )
        except psycopg.errors.ForeignKeyViolation as exc:
            if quotation.customer_id is not None:
                raise CustomerNotFoundError(quotation.customer_id) from exc
            raise
        return quotation

    def get(self, quotation_id: str) -> Quotation | None:
        if chr(0) in quotation_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT data FROM quotations WHERE id = %s", (quotation_id,)
            ).fetchone()
        return _quotation(row[0]) if row else None

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT data FROM quotations ORDER BY seq DESC LIMIT %s OFFSET %s",
                (limit, min(offset, _MAX_BIGINT)),
            ).fetchall()
        return [_quotation(row[0]) for row in rows]

    def add_customer(self, customer: CustomerRecord) -> CustomerRecord:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO customers (id, data) VALUES (%s, %s)",
                (customer.id, _json(customer)),
            )
        return customer

    def get_customer(self, customer_id: str) -> CustomerRecord | None:
        if chr(0) in customer_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT data FROM customers WHERE id = %s", (customer_id,)
            ).fetchone()
        return _customer(row[0]) if row else None

    def list_customers(self, limit: int = 50, offset: int = 0) -> list[CustomerRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT data FROM customers ORDER BY seq LIMIT %s OFFSET %s",
                (limit, min(offset, _MAX_BIGINT)),
            ).fetchall()
        return [_customer(row[0]) for row in rows]

    def list_customer_quotations(
        self, customer_id: str, limit: int = 50, offset: int = 0
    ) -> list[Quotation]:
        if chr(0) in customer_id:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT data FROM quotations WHERE customer_id = %s "
                "ORDER BY seq DESC LIMIT %s OFFSET %s",
                (customer_id, limit, min(offset, _MAX_BIGINT)),
            ).fetchall()
        return [_quotation(row[0]) for row in rows]
