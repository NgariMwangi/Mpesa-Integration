from fastapi import APIRouter

from app.routers import companies, wallets, transfers

api_router = APIRouter()
api_router.include_router(companies.router, prefix="/companies", tags=["companies"])
api_router.include_router(wallets.router, prefix="/wallets", tags=["wallets"])
api_router.include_router(transfers.router, prefix="/transfers", tags=["transfers"])
