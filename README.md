# QuoteFlow

QuoteFlow turns an item list into a quotation with automatic VAT calculation, customer details and quotation history. The planned stack is a React + TypeScript frontend, a FastAPI backend and PostgreSQL.

**Status: early backend slice (work in progress).** This repository currently contains the FastAPI backend for creating and retrieving quotations with correct VAT and discount math. PDF rendering, PostgreSQL, login and the React UI are **not built yet** (see the roadmap).

## What works today

- FastAPI app (`src/quoteflow/app.py`) with `GET /healthz`, `POST /quotations`, `GET /quotations` (history, newest first, `limit`/`offset`) and `GET /quotations/{id}`.
- Pydantic models for customers, line items and quotations (`src/quoteflow/models.py`), with input validation (quantities > 0, prices >= 0, percentages 0-100, ISO 4217 currency codes, email format).
- Pure-Python pricing module (`src/quoteflow/pricing.py`) using `Decimal` throughout:
  - configurable VAT rate in percent (default `5`, the UAE standard rate); individual lines can be marked `vat_exempt`;
  - per-line discount as a percentage or a fixed amount, plus an optional quotation-level discount percentage applied after line discounts;
  - VAT is charged on the amount after all discounts;
  - rounding to 2 decimal places, half-up, per line; quotation totals are the sums of the rounded line amounts, so lines always add up to the totals.
- Storage behind a `QuotationRepository` interface with in-memory (default) and SQLite implementations, so PostgreSQL can be swapped in later. Set `QUOTEFLOW_DB=/path/to/file.db` to use SQLite.
- Pytest suite covering VAT/rounding edge cases, discounts, validation and the API (including SQLite persistence), and GitHub Actions CI running `ruff` and `pytest`.

## Example

```bash
curl -X POST http://127.0.0.1:8000/quotations \
  -H 'Content-Type: application/json' \
  -d '{
    "customer": {"name": "Asha Rao", "company": "Example Trading LLC"},
    "items": [
      {"description": "Website design", "quantity": 2, "unit_price": 1500},
      {"description": "Hosting (1 year)", "quantity": 1, "unit_price": "499.99", "discount_percent": 10}
    ]
  }'
```

The response includes each line's `gross`, `discount`, `net`, `vat` and `total`, plus `totals` (`subtotal`, `discount_total`, `net_total`, `vat_total`, `grand_total`). Money values are returned as decimal strings to avoid floating-point drift.

## Run locally

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --group dev
uv run uvicorn quoteflow.app:app --reload
```

Interactive API docs: http://127.0.0.1:8000/docs

## Tests and lint

```bash
uv run pytest -q -W error
uv run ruff check .
```

## Roadmap

- [x] Backend slice: models, VAT/discount pricing, create/get/list quotation endpoints, tests, CI
- [ ] Branded PDF quotation rendering
- [ ] PostgreSQL repository (customer records and quotation history)
- [ ] Role-based login
- [ ] React + TypeScript frontend
- [ ] Docker setup

## License

[MIT](LICENSE)
