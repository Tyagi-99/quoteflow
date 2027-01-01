# QuoteFlow

QuoteFlow turns an item list into a quotation with automatic VAT calculation, customer details and quotation history. The planned stack is a React + TypeScript frontend, a FastAPI backend and PostgreSQL.

**Status: early backend slice (work in progress).** This repository currently contains the FastAPI backend for saving customers and creating, retrieving and rendering quotations as PDFs, with correct VAT and discount math. Login and the React UI are **not built yet** (see the roadmap).

## What works today

- FastAPI app (`src/quoteflow/app.py`) with `GET /healthz`, `POST /quotations`, `GET /quotations` (history, newest first, `limit`/`offset`) `GET /quotations/{id}` and `GET /quotations/{id}/pdf`.
- Saved customer records: `POST /customers`, `GET /customers` (oldest first, `limit`/`offset`), `GET /customers/{id}` and `GET /customers/{id}/quotations` (newest first, `limit`/`offset`).
- Pydantic models for customers, line items and quotations (`src/quoteflow/models.py`), with input validation (quantities > 0, prices >= 0, percentages 0-100, ISO 4217 currency codes, email format).
- Pure-Python pricing module (`src/quoteflow/pricing.py`) using `Decimal` throughout:
  - configurable VAT rate in percent (default `5`, the UAE standard rate); individual lines can be marked `vat_exempt`;
  - per-line discount as a percentage or a fixed amount, plus an optional quotation-level discount percentage applied after line discounts;
  - VAT is charged on the amount after all discounts;
  - rounding to 2 decimal places, half-up, per line; quotation totals are the sums of the rounded line amounts, so lines always add up to the totals.
- Storage behind a `QuotationRepository` interface with in-memory (default), SQLite and PostgreSQL (psycopg 3) implementations for both customers and quotations. See [Storage](#storage).
- Branded PDF rendering (`src/quoteflow/pdf.py`) with ReportLab: A4 documents with a brand header, quotation number and dates, customer details, line items, discounts, VAT, totals and notes. Long quotations span multiple pages with repeated table headings. PDFs are generated on request from the stored quotation and are not stored separately.
- Pytest suite covering VAT/rounding edge cases, discounts, validation, customers, quotation history, the API (including SQLite persistence) and extracted PDF content (using `pypdf`). GitHub Actions CI runs `ruff` and `pytest`, including PostgreSQL integration tests against a PostgreSQL service container.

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

## Customers and quotation history

Create a customer:

```bash
curl -X POST http://127.0.0.1:8000/customers \
  -H 'Content-Type: application/json' \
  -d '{"name": "Asha Rao", "company": "Example Trading LLC", "email": "asha@example.com"}'
```

Use the returned `id` as `customer_id` in `POST /quotations`, instead of the inline `customer` object. The quotation stores a snapshot of the customer's details. Get that customer's quotations with `GET /customers/CUSTOMER_ID/quotations`.

Quotations created with an inline `customer` object still work, but they are not linked to a saved customer; they appear only in the overall `GET /quotations` history. Updating and deleting customers are not implemented.

## Storage

`QUOTEFLOW_DATABASE_URL` selects storage and takes precedence over the existing `QUOTEFLOW_DB` setting:

| Value | Storage |
|---|---|
| `postgresql://user:password@host:5432/dbname` | PostgreSQL |
| `sqlite:///quoteflow.db` | SQLite file relative to the current directory |
| `sqlite:////absolute/path/quoteflow.db` | SQLite file at an absolute path |
| `memory://` | In-memory (default) |

PostgreSQL URLs also accept the `postgres://` and `postgresql+psycopg://` schemes. Keep credentials in environment variables, not in the repository.

```bash
export QUOTEFLOW_DATABASE_URL="postgresql://quoteflow:quoteflow@localhost:5432/quoteflow"
uv run uvicorn quoteflow.app:app --reload
```

If `QUOTEFLOW_DATABASE_URL` is unset, `QUOTEFLOW_DB=/path/to/file.db` still selects SQLite; otherwise storage is in-memory. Tables are created automatically at startup. Existing SQLite quotation data remains readable. There is no versioned migration tool or automatic transfer of data between storage backends. The PostgreSQL repository opens a new connection for each operation; it does not use a connection pool.

## PDF quotations

Use the `id` returned when creating a quotation:

```bash
curl -o quotation.pdf http://127.0.0.1:8000/quotations/QUOTATION_ID/pdf
```

The endpoint returns `application/pdf`, or 404 if the quotation does not exist. Set `QUOTEFLOW_BRAND_NAME` before starting the server to change the brand name (default `QuoteFlow`):

```bash
QUOTEFLOW_BRAND_NAME="Example Studio" uv run uvicorn quoteflow.app:app --reload
```

The PDF uses ReportLab's built-in Helvetica fonts, which support Latin text. Logos, custom templates, and Arabic, Hindi or other right-to-left and non-Latin scripts are not supported.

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

By default, tests use in-memory storage and SQLite, and PostgreSQL integration tests are skipped. To also run the PostgreSQL tests, set `DATABASE_URL` to a test database whose user can create schemas:

```bash
DATABASE_URL="postgresql://quoteflow:quoteflow@localhost:5432/quoteflow_test" uv run pytest -q -W error
```

Each PostgreSQL test creates and drops its own schema.

## Roadmap

- [x] Backend slice: models, VAT/discount pricing, create/get/list quotation endpoints, tests, CI
- [x] Branded PDF quotation rendering (text-based A4 PDF with a configurable brand name)
- [x] PostgreSQL repository (customer records and quotation history)
- [ ] Role-based login
- [ ] React + TypeScript frontend
- [ ] Docker setup

## License

[MIT](LICENSE)
