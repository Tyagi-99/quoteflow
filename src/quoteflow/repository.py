"""Quotation storage behind a small interface.

``InMemoryQuotationRepository`` and ``SQLiteQuotationRepository`` implement the
same :class:`QuotationRepository` protocol, so a PostgreSQL implementation can be
added later without changing the API layer.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Protocol

from quoteflow.models import Quotation


class QuotationRepository(Protocol):
    """Storage operations the API depends on."""

    def next_number(self) -> str: ...

    def add(self, quotation: Quotation) -> Quotation: ...

    def get(self, quotation_id: str) -> Quotation | None: ...

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]: ...


def format_number(sequence: int) -> str:
    """Human-readable quotation number, e.g. ``QF-0001``."""
    return f"QF-{sequence:04d}"


class InMemoryQuotationRepository:
    """Process-local storage; data is lost when the process stops."""

    def __init__(self) -> None:
        self._items: dict[str, Quotation] = {}
        self._sequence = 0
        self._lock = threading.Lock()

    def next_number(self) -> str:
        with self._lock:
            self._sequence += 1
            return format_number(self._sequence)

    def add(self, quotation: Quotation) -> Quotation:
        with self._lock:
            self._items[quotation.id] = quotation
        return quotation

    def get(self, quotation_id: str) -> Quotation | None:
        return self._items.get(quotation_id)

    def list(self, limit: int = 50, offset: int = 0) -> list[Quotation]:
        ordered = sorted(self._items.values(), key=lambda q: q.created_at, reverse=True)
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
            self._conn.execute(
                "INSERT INTO quotations (id, seq, created_at, data) VALUES (?, ?, ?, ?)",
                (
                    quotation.id,
                    seq,
                    quotation.created_at.isoformat(),
                    quotation.model_dump_json(),
                ),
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
