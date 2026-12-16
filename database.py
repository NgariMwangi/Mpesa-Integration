from sqlalchemy import Column, Integer, String, Float, DateTime
from datetime import datetime
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class StkPushTransaction(Base):
    __tablename__ = "stk_push_transactions"

    id = Column(Integer, primary_key=True, index=True)
    merchant_request_id = Column(String, unique=True, nullable=False)  # Unique identifier for the STK push
    checkout_request_id = Column(String, unique=True, nullable=False)  # Unique identifier for checkout
    phone_number = Column(String, nullable=False)  # Customer's phone number
    account_reference=Column(String, nullable=False)
    amount = Column(Float, nullable=False)  # Amount requested
    status = Column(String, default="Pending")  # Status of the transaction
    result_code = Column(Integer, nullable=True)  # Callback result code
    result_desc = Column(String, nullable=True)  # Callback result description
    created_at = Column(DateTime, default=datetime.utcnow)  # Time when the transaction was initiated
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)  # Last update time

class Transaction(Base):
    """
    Database model to store transaction details.
    """
    __tablename__ = 'paybill_offline'

    id = Column(Integer, primary_key=True,  index=True)
    account_reference=Column(String, nullable=False)
    transaction_number = Column(String, nullable=False)
    trans_amount = Column(Float, nullable=False)
    first_name = Column(String, nullable=False)
    phone_number = Column(String, nullable=True)
    trans_time = Column(String, nullable=False)
    full_name = Column(String, nullable=True)

class B2CPayout(Base):
    __tablename__ = "b2c_payouts"

    id = Column(Integer, primary_key=True)
    idempotency_key = Column(String(128), unique=True, nullable=False)
    originator_conversation_id = Column(String(64), unique=True, nullable=False)
    conversation_id = Column(String(128), nullable=True, index=True)
    phone_number = Column(String(12), nullable=False)
    amount = Column(Integer, nullable=False)
    command_id = Column(String(32), nullable=False)
    remarks = Column(String(100), nullable=False)
    status = Column(String(32), nullable=False, default="SUBMITTING")
    result_code = Column(Integer, nullable=True)
    result_desc = Column(String(500), nullable=True)
    receipt_number = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class BalanceQuery(Base):
    __tablename__ = "balance_queries"

    id = Column(String(32), primary_key=True)
    status = Column(String(32), nullable=False, default="SUBMITTING")
    originator_conversation_id = Column(String(128), nullable=True)
    conversation_id = Column(String(128), nullable=True)
    result_code = Column(Integer, nullable=True)
    result_desc = Column(String(500), nullable=True)
    account_balance = Column(String(4000), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
