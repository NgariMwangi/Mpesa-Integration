# M-Pesa integration

FastAPI service for STK pushes and C2B payments. Use sandbox credentials and a publicly reachable HTTPS callback URL while testing.

## Configuration

Copy `.env.example` to `.env` and fill in the settings. Set `API_KEY` to a long random secret; send it as `X-API-Key` on `/stkpush`, `/mpesa/c2b/registerurl`, `/transactions/{account_reference}`, and `/all`. Docker Compose starts PostgreSQL and persists its data in the `postgres-data` named volume. Set `POSTGRES_DB`, `POSTGRES_USER`, and a strong `POSTGRES_PASSWORD` in `.env`. Existing deployments must explicitly set `DATABASE_URL` to their existing database to retain access to its data; a new PostgreSQL container does not import data from SQLite or another server. An explicit `DATABASE_URL` overrides the Compose database. Without Docker, the app defaults to SQLite unless configured otherwise.

Do not mix sandbox credentials with the production URL or shortcode. The application does not use the old hardcoded credentials. Rotate all credentials previously present in the source and environment files, including the database and M-Pesa initiator credentials.

PostgreSQL initialization settings apply only when the volume is first created; changing them later does not update an existing database user or password. Back up data before making database changes, and do not delete the volume unless you intend to erase its data.

Run `docker compose up --build` and open `http://localhost:8010/docs`. For local development install `requirements.txt`, then run `uvicorn main:app --reload`.

`POST /mpesa/c2b/registerurl` now uses configured callback URLs and has no request body. Successful and failed STK callbacks update the transaction status, and the lookup endpoints return both C2B and STK records. Status query enrichment is optional: set `QUERY_C2B_STATUS=true` and configure the initiator, security credential, result and timeout URLs.

Callback endpoints must be publicly reachable. They do not authenticate the caller; restrict access at your reverse proxy using Safaricom's current published network and integration guidance and independently verify payment status before providing value. The existing database schema uses floating point amounts and has no unique constraint on C2B transaction numbers, so concurrent duplicate callbacks can still create duplicates. Plan a migration to integer minor units and a database uniqueness constraint after reconciling existing data. STK receipt metadata is not yet persisted.
