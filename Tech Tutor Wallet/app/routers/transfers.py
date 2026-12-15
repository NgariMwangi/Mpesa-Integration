from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_company
from app.models.company import Company
from app.schemas.transfer import TransferRequest, TransferResponse
from app.services.wallet_service import WalletService

router = APIRouter()


@router.post("", response_model=TransferResponse)
def transfer(
    payload: TransferRequest,
    db: Session = Depends(get_db),
    company: Company = Depends(get_company),
):
    """
    Internal transfer between wallets. Idempotent via idempotency_key.
    Double-entry: debit from source, credit to destination.
    """
    txn, error = WalletService.transfer(
        db=db,
        company=company,
        from_wallet_id=payload.from_wallet_id,
        to_wallet_id=payload.to_wallet_id,
        amount_cents=payload.amount_cents,
        idempotency_key=payload.idempotency_key,
        reference=payload.reference,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)
    if txn.status == "FAILED":
        raise HTTPException(status_code=400, detail=txn.metadata_json or "Transfer failed")
    return TransferResponse(
        transaction_id=txn.id,
        status=txn.status,
        from_wallet_id=payload.from_wallet_id,
        to_wallet_id=payload.to_wallet_id,
        amount_cents=payload.amount_cents,
        created_at=txn.created_at,
    )
