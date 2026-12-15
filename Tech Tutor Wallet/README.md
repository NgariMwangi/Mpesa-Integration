# Tech Tutor Wallet

Multi-tenant wallet SaaS. Ledger is source of truth. All amounts in minor units (cents). ACID-compliant, double-entry accounting.

## Project structure

```
Tech Tutor wallet/
├── app/
│   ├── __init__.py
│   ├── main.py           # FastAPI app
│   ├── config.py         # Settings
│   ├── database.py       # Engine, session
│   ├── dependencies.py   # Auth (get_company)
│   ├── models/           # SQLAlchemy models
│   ├── schemas/          # Pydantic schemas
│   ├── routers/          # Route handlers
│   └── services/         # Business logic (wallet_service)
├── tests/
├── .env.example
├── requirements.txt
└── README.md
```

## Setup

1. Copy `.env.example` to `.env` and set `DATABASE_URL`
2. Create database: `createdb tech_tutor_wallet`
3. Install: `pip install -r requirements.txt`
4. Run: `uvicorn app.main:app --reload`

## Auth

Use `X-API-Key` header with company api_key. Create company via `POST /companies` to get api_key.

## Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/companies` | — | Create company, returns api_key |
| GET | `/wallets` | X-API-Key | List wallets |
| POST | `/wallets` | X-API-Key | Create wallet |
| GET | `/wallets/{id}` | X-API-Key | Get wallet |
| POST | `/transfers` | X-API-Key | Transfer (idempotency_key required) |

## Principles

- All amounts in **cents** (integer)
- **Ledger** is source of truth; balance is cached
- **Double-entry**: debit + credit = 0 per transaction
- **Idempotency**: use idempotency_key on transfers
- **Tenant isolation**: every query scoped by company_id
