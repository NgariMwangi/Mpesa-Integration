from sqlalchemy import Column, Integer, BigInteger, String, DateTime, ForeignKey
from datetime import datetime

from app.models.base import Base


class LedgerEntry(Base):
    """Immutable. Debit = negative, Credit = positive. Sum per transaction must equal zero."""
    __tablename__ = "ledger_entries"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    wallet_id = Column(Integer, ForeignKey("wallets.id"), nullable=False, index=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id"), nullable=False, index=True)
    amount_cents = Column(BigInteger, nullable=False)  # Negative = debit, Positive = credit
    reference = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
