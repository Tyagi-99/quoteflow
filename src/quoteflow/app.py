"""FastAPI application for QuoteFlow."""

from __future__ import annotations

import os
import re
from typing import Annotated
from urllib.parse import unquote
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status

from quoteflow import __version__
from quoteflow.models import Customer, CustomerRecord, Quotation, QuotationCreate, utcnow
from quoteflow.pdf import DEFAULT_BRAND_NAME, render_quotation_pdf
from quoteflow.pricing import PricingError
from quoteflow.repository import (
    CustomerNotFoundError,
    InMemoryQuotationRepository,
    QuotationRepository,
    SQLiteQuotationRepository,
)
from quoteflow.service import create_quotation


def repository_from_url(url: str) -> QuotationRepository:
    """Build a repository from a database URL without exposing credentials in errors."""
    scheme = url.partition("://")[0]
    if scheme in {"postgresql", "postgres", "postgresql+psycopg"}:
        from quoteflow.postgres import PostgresQuotationRepository

        return PostgresQuotationRepository(url)
    if url == "memory://":
        return InMemoryQuotationRepository()
    if url.startswith("sqlite:///"):
        raw_path = url[len("sqlite:///") :]
        path = unquote(raw_path)
        if "?" in raw_path or "#" in raw_path or path in {"", "/"}:
            raise ValueError("expected sqlite:///relative.db or sqlite:////absolute/path.db")
        return SQLiteQuotationRepository(path)
    raise ValueError(
        "unsupported QUOTEFLOW_DATABASE_URL; use postgresql://, sqlite:/// or memory://"
    )


def build_repository() -> QuotationRepository:
    """Choose storage from QUOTEFLOW_DATABASE_URL, falling back to QUOTEFLOW_DB."""
    url = os.environ.get("QUOTEFLOW_DATABASE_URL", "").strip()
    if url:
        return repository_from_url(url)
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
        except CustomerNotFoundError as exc:
            raise HTTPException(status_code=404, detail="customer not found") from exc
        except PricingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/quotations", response_model=list[Quotation], tags=["quotations"])
    def list_quotations(
        repo: RepoDep,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Quotation]:
        return repo.list(limit=limit, offset=offset)

    def require_customer(repo: QuotationRepository, customer_id: str) -> CustomerRecord:
        customer = repo.get_customer(customer_id)
        if customer is None:
            raise HTTPException(status_code=404, detail="customer not found")
        return customer

    @app.post(
        "/customers",
        response_model=CustomerRecord,
        status_code=status.HTTP_201_CREATED,
        tags=["customers"],
    )
    def post_customer(payload: Customer, repo: RepoDep) -> CustomerRecord:
        return repo.add_customer(
            CustomerRecord(**payload.model_dump(), id=uuid4().hex, created_at=utcnow())
        )

    @app.get("/customers", response_model=list[CustomerRecord], tags=["customers"])
    def list_customers(
        repo: RepoDep,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[CustomerRecord]:
        return repo.list_customers(limit=limit, offset=offset)

    @app.get("/customers/{customer_id}", response_model=CustomerRecord, tags=["customers"])
    def get_customer(customer_id: str, repo: RepoDep) -> CustomerRecord:
        return require_customer(repo, customer_id)

    @app.get(
        "/customers/{customer_id}/quotations",
        response_model=list[Quotation],
        tags=["customers"],
    )
    def list_customer_quotations(
        customer_id: str,
        repo: RepoDep,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Quotation]:
        require_customer(repo, customer_id)
        return repo.list_customer_quotations(customer_id, limit=limit, offset=offset)

    @app.get("/quotations/{quotation_id}", response_model=Quotation, tags=["quotations"])
    def get_quotation(
        quotation_id: str,
        repo: RepoDep,
    ) -> Quotation:
        quotation = repo.get(quotation_id)
        if quotation is None:
            raise HTTPException(status_code=404, detail="quotation not found")
        return quotation

    @app.get(
        "/quotations/{quotation_id}/pdf",
        response_class=Response,
        tags=["quotations"],
        responses={
            200: {
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
                "description": "Quotation rendered as a PDF",
            },
            404: {"description": "Quotation not found"},
        },
    )
    def get_quotation_pdf(
        quotation_id: str,
        repo: RepoDep,
    ) -> Response:
        quotation = repo.get(quotation_id)
        if quotation is None:
            raise HTTPException(status_code=404, detail="quotation not found")
        brand = os.environ.get("QUOTEFLOW_BRAND_NAME", "").strip() or DEFAULT_BRAND_NAME
        filename = re.sub(r"[^A-Za-z0-9._-]", "_", quotation.number)
        return Response(
            content=render_quotation_pdf(quotation, brand_name=brand),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="quotation-{filename}.pdf"'},
        )

    return app


app = create_app()
