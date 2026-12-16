# M-Pesa integration

FastAPI service for STK pushes and C2B payments. Use sandbox credentials and a publicly reachable HTTPS callback URL while testing.

## Configuration

Copy `.env.example` to `.env` and fill in the settings. Set `API_KEY` to a long random secret; send it as `X-API-Key` on `/stkpush`, `/mpesa/c2b/registerurl`, `/transactions/{account_reference}`, and `/all`. Docker Compose starts PostgreSQL and persists its data in the `postgres-data` named volume. Set `POSTGRES_DB`, `POSTGRES_USER`, and a strong `POSTGRES_PASSWORD` in `.env`. Existing deployments must explicitly set `DATABASE_URL` to their existing database to retain access to its data; a new PostgreSQL container does not import data from SQLite or another server. An explicit `DATABASE_URL` overrides the Compose database. Without Docker, the app defaults to SQLite unless configured otherwise.

Do not mix sandbox credentials with the production URL or shortcode. The application does not use the old hardcoded credentials. Rotate all credentials previously present in the source and environment files, including the database and M-Pesa initiator credentials.

PostgreSQL initialization settings apply only when the volume is first created; changing them later does not update an existing database user or password. Back up data before making database changes, and do not delete the volume unless you intend to erase its data.

Run `docker compose up --build` and open `http://localhost:8010/docs`. For local development install `requirements.txt`, then run `uvicorn main:app --reload`.

`POST /mpesa/c2b/registerurl` now uses configured callback URLs and has no request body. Successful and failed STK callbacks update the transaction status, and the lookup endpoints return both C2B and STK records. Status query enrichment is optional: set `QUERY_C2B_STATUS=true` and configure the initiator, security credential, result and timeout URLs.

Callback endpoints must be publicly reachable. They do not authenticate the caller; restrict access at your reverse proxy using Safaricom's current published network and integration guidance and independently verify payment status before providing value. The existing database schema uses floating point amounts and has no unique constraint on C2B transaction numbers, so concurrent duplicate callbacks can still create duplicates. Plan a migration to integer minor units and a database uniqueness constraint after reconciling existing data. STK receipt metadata is not yet persisted.


## B2C payouts

B2C is disabled by default. Configure `B2C_API_KEY` (a separate long random secret), `B2C_MAX_AMOUNT` (maximum whole KES per payout), `B2C_RESULT_URL`, `B2C_TIMEOUT_URL`, `BUSINESS_SHORTCODE`, `INITIATOR_NAME`, and `SECURITY_CREDENTIAL`, then explicitly set `B2C_ENABLED=true`. Use credentials and callback URLs appropriate to the selected `BASE_URL`. Configure the reverse proxy to expose `/b2c/result` and `/b2c/timeout` and restrict callback access according to Safaricom's guidance. **The callbacks are not cryptographically authenticated; restrict access and independently verify results before treating a payout as settled.**

Create a payout with `POST /b2c`, headers `X-B2C-API-Key` and `Idempotency-Key`, and JSON such as `{"phone_number":"254712345678","amount":100,"command_id":"BusinessPayment","remarks":"Payment"}`. The amount is in whole KES. Use a new, unique idempotency key for each intended payment; reuse the same key only to retrieve the same request. Look up a payout with `GET /b2c/{idempotency_key}` using `X-B2C-API-Key`.

`SUBMITTING` and `PENDING` do not mean the customer was paid. `UNKNOWN` means the outcome needs reconciliation; a timeout or communication error may still have resulted in a payout. Never submit another payment until the prior outcome has been checked with Safaricom. `SUCCESS` and `FAILED` reflect an unverified callback until independently reconciled. `NOT_SUBMITTED` means authentication failed before sending the payment request. A crash can leave a record in `SUBMITTING`; investigate it the same way as `UNKNOWN`. A timeout callback must include the `Result.OriginatorConversationID`; otherwise it is rejected and the payout must be reconciled manually. Callback payload formats and B2C v3 support must be verified against your Daraja account and sandbox before production use.

The new `b2c_payouts` table is created when the application starts; existing tables are not modified. Back up the database before deployment. SQLite is not suitable for production concurrency; use PostgreSQL. This implementation does not enforce aggregate payout limits, multi-user authorization, or verify payment callbacks, and needs those controls before production use.


## Check account balances

Configure `BALANCE_RESULT_URL` and `BALANCE_TIMEOUT_URL` as the public HTTPS base paths for the callback endpoints, e.g. `https://example.com/balance/result` and `https://example.com/balance/timeout`. The app appends a unique query ID. Ensure the proxy forwards the complete paths. `BUSINESS_SHORTCODE`, `INITIATOR_NAME`, and `SECURITY_CREDENTIAL` must be authorized for account balance queries. The endpoints use the dedicated `X-B2C-API-Key`.

Call `POST /balance` with no body. The response is `202` with a `query_id`; `PENDING` is an acknowledgement, not a balance. Then poll `GET /balance/{query_id}` using the same header. `SUCCESS` includes the raw Safaricom `AccountBalance` string, potentially containing several account types; distinguish the relevant payout account and do not sum accounts. `FAILED` includes Safaricom's result code and description. `INCOMPLETE` means no usable balance was supplied; `UNKNOWN` means the outcome is uncertain. The `balance_queries` table is created on startup. Balance callbacks are not authenticated; restrict callback access at the reverse proxy using Safaricom's network guidance and independently verify results. Do not log callback payloads because they include financial information. A query ID is for correlation, not authentication.
