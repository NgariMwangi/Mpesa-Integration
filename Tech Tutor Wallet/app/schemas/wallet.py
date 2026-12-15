from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional


class WalletCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    currency: str = Field(..., min_length=3, max_length=3)


class WalletResponse(BaseModel):
    id: int
    company_id: int
    name: str
    currency: str
    status: str
    balance_cents: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
