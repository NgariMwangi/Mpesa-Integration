from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_company
from app.models.company import Company
from app.schemas.company import CompanyCreate, CompanyResponse
from app.services.wallet_service import WalletService

router = APIRouter()


@router.post("", response_model=CompanyResponse)
def create_company(payload: CompanyCreate, db: Session = Depends(get_db)):
    """Register a new company (tenant). Returns api_key for authentication."""
    api_key = WalletService.generate_api_key()
    company = Company(name=payload.name, api_key=api_key)
    db.add(company)
    db.commit()
    db.refresh(company)
    return company
