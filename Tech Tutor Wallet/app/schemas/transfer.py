from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional


class TransferRequest(BaseModel):
    from_wallet_id: int
    to_wallet_id: int
    amount_cents: int = Field(..., gt=0)
    idempotency_key: str = Field(..., min_length=1, max_length=255)
    reference: Optional[str] = None


class TransferResponse(BaseModel):
    transaction_id: int
    status: str
    from_wallet_id: int
    to_wallet_id: int
    amount_cents: int
    created_at: datetime

    class Config:
        from_attributes = True
