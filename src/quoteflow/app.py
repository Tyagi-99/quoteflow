"""FastAPI application for QuoteFlow."""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from quoteflow import __version__
from quoteflow.models import Quotation, QuotationCreate
from quoteflow.pricing import PricingError
from quoteflow.repository import (
    InMemoryQuotationRepository,
    QuotationRepository,
    SQLiteQuotationRepository,
)
from quoteflow.service import create_quotation


def build_repository() -> QuotationRepository:
    """Choose storage from ``QUOTEFLOW_DB`` (unset/``memory`` or a SQLite path)."""
    target = os.environ.get("QUOTEFLOW_DB", "memory")
    if target == "memory":
        return InMemoryQuotationRepository()
    return SQLiteQuotationRepository(target)


def get_repository(request: Request) -> QuotationRepository:
    return request.app.state.repository


RepoDep = Annotated[QuotationRepository, Depends(get_repository)]


def create_app(repository: QuotationRepository | None = None) -> FastAPI:
    app = FastAPI(
        title="QuoteFlow API",
        version=__version__,
        description="Create and retrieve quotations with automatic VAT calculation.",
    )
    app.state.repository = repository if repository is not None else build_repository()

    @app.get("/healthz", tags=["system"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/quotations",
        response_model=Quotation,
        status_code=status.HTTP_201_CREATED,
        tags=["quotations"],
    )
    def post_quotation(
        payload: QuotationCreate,
        repo: RepoDep,
    ) -> Quotation:
        try:
            return create_quotation(payload, repo)
        except PricingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/quotations", response_model=list[Quotation], tags=["quotations"])
    def list_quotations(
        repo: RepoDep,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Quotation]:
        return repo.list(limit=limit, offset=offset)

    @app.get("/quotations/{quotation_id}", response_model=Quotation, tags=["quotations"])
    def get_quotation(
        quotation_id: str,
        repo: RepoDep,
    ) -> Quotation:
        quotation = repo.get(quotation_id)
        if quotation is None:
            raise HTTPException(status_code=404, detail="quotation not found")
        return quotation

    return app


app = create_app()
