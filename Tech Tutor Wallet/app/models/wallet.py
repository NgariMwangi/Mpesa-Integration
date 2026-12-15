from sqlalchemy import Column, Integer, String, BigInteger, DateTime, ForeignKey
from datetime import datetime

from app.models.base import Base


class Wallet(Base):
    __tablename__ = "wallets"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    currency = Column(String(3), nullable=False)
    status = Column(String(32), nullable=False, default="active")  # active, frozen, disabled
    balance_cents = Column(BigInteger, nullable=False, default=0)  # Cached; ledger is source of truth
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
