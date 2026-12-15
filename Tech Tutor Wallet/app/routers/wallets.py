from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_company
from app.models.company import Company
from app.models.wallet import Wallet
from app.schemas.wallet import WalletCreate, WalletResponse

router = APIRouter()


@router.get("", response_model=list[WalletResponse])
def list_wallets(
    db: Session = Depends(get_db),
    company: Company = Depends(get_company),
):
    """List all wallets for the company. Scoped by company_id."""
    wallets = db.query(Wallet).filter(Wallet.company_id == company.id).all()
    return wallets


@router.post("", response_model=WalletResponse)
def create_wallet(
    payload: WalletCreate,
    db: Session = Depends(get_db),
    company: Company = Depends(get_company),
):
    """Create a new wallet. Never trust client-provided company_id."""
    wallet = Wallet(
        company_id=company.id,
        name=payload.name,
        currency=payload.currency.upper(),
        status="active",
        balance_cents=0,
    )
    db.add(wallet)
    db.commit()
    db.refresh(wallet)
    return wallet


@router.get("/{wallet_id}", response_model=WalletResponse)
def get_wallet(
    wallet_id: int,
    db: Session = Depends(get_db),
    company: Company = Depends(get_company),
):
    """Get wallet by id. Must belong to company."""
    wallet = db.query(Wallet).filter(
        Wallet.id == wallet_id,
        Wallet.company_id == company.id,
    ).first()
    if not wallet:
        raise HTTPException(status_code=404, detail="Wallet not found")
    return wallet
