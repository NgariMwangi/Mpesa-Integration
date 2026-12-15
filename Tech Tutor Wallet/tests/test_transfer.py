import pytest
from app.models.company import Company
from app.models.wallet import Wallet
from app.database import get_db
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.base import Base

SQLITE_TEST_URL = "sqlite:///:memory:"
engine = create_engine(SQLITE_TEST_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="function")
def db():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture
def company(db):
    c = Company(name="Test Co", api_key="test-api-key-123")
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


@pytest.fixture
def wallets(db, company):
    w1 = Wallet(company_id=company.id, name="Wallet A", currency="KES", status="active", balance_cents=10000)
    w2 = Wallet(company_id=company.id, name="Wallet B", currency="KES", status="active", balance_cents=0)
    db.add(w1)
    db.add(w2)
    db.commit()
    db.refresh(w1)
    db.refresh(w2)
    return w1, w2


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def test_transfer_success(db, company, wallets):
    """Unit test: transfer deducts from source and credits destination."""
    from app.services.wallet_service import WalletService

    w1, w2 = wallets
    txn, error = WalletService.transfer(
        db=db,
        company=company,
        from_wallet_id=w1.id,
        to_wallet_id=w2.id,
        amount_cents=5000,
        idempotency_key="key-1",
    )
    assert error is None
    assert txn.status == "SUCCESS"

    db.refresh(w1)
    db.refresh(w2)
    assert w1.balance_cents == 5000
    assert w2.balance_cents == 5000


def test_transfer_insufficient_balance(db, company, wallets):
    from app.services.wallet_service import WalletService

    w1, w2 = wallets
    txn, error = WalletService.transfer(
        db=db,
        company=company,
        from_wallet_id=w1.id,
        to_wallet_id=w2.id,
        amount_cents=20000,
        idempotency_key="key-2",
    )
    assert error == "Insufficient balance"
    assert txn.status == "FAILED"

    db.refresh(w1)
    db.refresh(w2)
    assert w1.balance_cents == 10000
    assert w2.balance_cents == 0


def test_transfer_idempotency(db, company, wallets):
    """Retry with same idempotency_key returns same result, no double movement."""
    from app.services.wallet_service import WalletService

    w1, w2 = wallets
    txn1, _ = WalletService.transfer(
        db=db,
        company=company,
        from_wallet_id=w1.id,
        to_wallet_id=w2.id,
        amount_cents=3000,
        idempotency_key="key-3",
    )
    txn2, _ = WalletService.transfer(
        db=db,
        company=company,
        from_wallet_id=w1.id,
        to_wallet_id=w2.id,
        amount_cents=3000,
        idempotency_key="key-3",
    )
    assert txn1.id == txn2.id
    db.refresh(w1)
    db.refresh(w2)
    assert w1.balance_cents == 7000
    assert w2.balance_cents == 3000
