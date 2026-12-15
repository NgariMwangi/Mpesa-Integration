from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import init_db
from app.routers import api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Tech Tutor Wallet API",
    description="Multi-tenant wallet SaaS. Ledger is source of truth. All amounts in minor units (cents).",
    lifespan=lifespan,
)

app.include_router(api_router)


@app.get("/health")
def health():
    return {"status": "ok"}
