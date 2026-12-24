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


# Tenant accounting uses integer minor units; legacy transaction tables remain unchanged.
from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint

class Organization(Base):
    __tablename__ = "organizations"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    prefix = Column(String(12), unique=True, nullable=False, index=True)
    c2b_key_hash = Column(String(64), unique=True, nullable=False)
    b2c_key_hash = Column(String(64), unique=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

class FeeBand(Base):
    __tablename__ = "organization_fee_bands"
    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    min_cents = Column(BigInteger, nullable=False)
    max_cents = Column(BigInteger, nullable=False)
    fee_cents = Column(BigInteger, nullable=False)

class TenantEntry(Base):
    __tablename__ = "organization_ledger"
    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    kind = Column(String(32), nullable=False)
    amount_cents = Column(BigInteger, nullable=False)
    reference = Column(String(128), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "kind", "reference", name="uq_org_entry_reference"),)

class TenantDeposit(Base):
    __tablename__ = "organization_deposits"
    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    receipt = Column(String(128), unique=True, nullable=False)
    amount_cents = Column(BigInteger, nullable=False)
    account_reference = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, default="VERIFIED")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

class TenantPayout(Base):
    __tablename__ = "organization_payout_requests"
    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False)
    phone_number = Column(String(12), nullable=False)
    amount_cents = Column(BigInteger, nullable=False)
    provider_fee_cents = Column(BigInteger, nullable=False)
    organization_fee_cents = Column(BigInteger, nullable=False)
    status = Column(String(32), nullable=False, default="RESERVED")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "idempotency_key", name="uq_org_payout_key"),)


class DepositCandidate(Base):
    """Untrusted payment notification; never itself an authorization to credit  funds."""
    __tablename__ = "deposit_candidates"
    id = Column(Integer, primary_key=True)
    receipt = Column(String(128), unique=True, nullable=False, index=True)
    account_reference = Column(String(128), nullable=False)
    amount_cents = Column(BigInteger, nullable=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    status = Column(String(32), nullable=False)
    reason = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
