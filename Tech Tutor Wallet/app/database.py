from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.config import DATABASE_URL
from app.models.base import Base

# Import all models so Base.metadata registers them
from app.models import Company, User, Wallet, Transaction, LedgerEntry, AuditLog  # noqa: F401

_connect_args = {}
if DATABASE_URL and "sqlite" in DATABASE_URL:
    _connect_args["check_same_thread"] = False
engine = create_engine(DATABASE_URL, connect_args=_connect_args if _connect_args else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db():
    """Create tables. Call on app startup."""
    Base.metadata.create_all(bind=engine)


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
