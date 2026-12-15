from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text
from datetime import datetime

from app.models.base import Base


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    type = Column(String(32), nullable=False)  # transfer, deposit, withdrawal
    status = Column(String(32), nullable=False, default="PENDING")  # PENDING, SUCCESS, FAILED
    idempotency_key = Column(String(255), unique=True, nullable=True, index=True)
    external_reference = Column(String(255), unique=True, nullable=True, index=True)
    reference = Column(String(255), nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
