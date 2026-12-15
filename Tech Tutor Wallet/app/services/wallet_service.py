"""
ACID-safe wallet transfer logic.
- Runs in single DB transaction
- SELECT FOR UPDATE on affected wallets
- Validates balance AFTER locks
- Double-entry: debit + credit = 0
- Idempotent via idempotency_key
"""
import uuid
from typing import Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.models.company import Company
from app.models.wallet import Wallet
from app.models.transaction import Transaction
from app.models.ledger_entry import LedgerEntry


class WalletService:
    @staticmethod
    def generate_api_key() -> str:
        return uuid.uuid4().hex

    @staticmethod
    def transfer(
        db: Session,
        company: Company,
        from_wallet_id: int,
        to_wallet_id: int,
        amount_cents: int,
        idempotency_key: str,
        reference: str | None = None,
    ) -> Tuple[Transaction, str | None]:
        """
        Internal transfer. Returns (transaction, error_message).
        If error_message is not None, transaction is FAILED.
        """
        if from_wallet_id == to_wallet_id:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "Same wallet"),
                "Same wallet",
            )

        if amount_cents <= 0:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "Invalid amount"),
                "Amount must be positive",
            )

        # Idempotency: return existing if key exists
        existing = db.query(Transaction).filter(
            Transaction.company_id == company.id,
            Transaction.idempotency_key == idempotency_key,
        ).first()
        if existing:
            if existing.status == "SUCCESS":
                return existing, None
            # Failed: return same error for idempotency
            import json
            err = "Transfer failed"
            if existing.metadata_json:
                try:
                    m = json.loads(existing.metadata_json)
                    err = m.get("error", err)
                except Exception:
                    pass
            return existing, err

        # Lock wallets (SELECT FOR UPDATE)
        from_wallet = db.query(Wallet).filter(
            Wallet.id == from_wallet_id,
            Wallet.company_id == company.id,
        ).with_for_update().first()
        to_wallet = db.query(Wallet).filter(
            Wallet.id == to_wallet_id,
            Wallet.company_id == company.id,
        ).with_for_update().first()

        if not from_wallet:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "From wallet not found"),
                "From wallet not found",
            )
        if not to_wallet:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "To wallet not found"),
                "To wallet not found",
            )

        if from_wallet.currency != to_wallet.currency:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "Currency mismatch"),
                "Currency mismatch",
            )

        if from_wallet.status != "active":
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "From wallet not active"),
                "From wallet not active",
            )
        if to_wallet.status != "active":
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "To wallet not active"),
                "To wallet not active",
            )

        if from_wallet.balance_cents < amount_cents:
            return (
                WalletService._create_failed_txn(db, company, from_wallet_id, to_wallet_id, amount_cents, idempotency_key, "Insufficient balance"),
                "Insufficient balance",
            )

        # Create transaction record
        txn = Transaction(
            company_id=company.id,
            type="transfer",
            status="PENDING",
            idempotency_key=idempotency_key,
            reference=reference,
        )
        db.add(txn)
        db.flush()

        # Ledger: debit from_wallet (negative), credit to_wallet (positive)
        debit = LedgerEntry(
            company_id=company.id,
            wallet_id=from_wallet_id,
            transaction_id=txn.id,
            amount_cents=-amount_cents,
            reference=reference,
        )
        credit = LedgerEntry(
            company_id=company.id,
            wallet_id=to_wallet_id,
            transaction_id=txn.id,
            amount_cents=amount_cents,
            reference=reference,
        )
        db.add(debit)
        db.add(credit)

        # Update cached balances
        from_wallet.balance_cents -= amount_cents
        to_wallet.balance_cents += amount_cents

        txn.status = "SUCCESS"
        db.commit()
        db.refresh(txn)
        return txn, None

    @staticmethod
    def _create_failed_txn(
        db: Session,
        company: Company,
        from_wallet_id: int,
        to_wallet_id: int,
        amount_cents: int,
        idempotency_key: str,
        reason: str,
    ) -> Transaction:
        txn = Transaction(
            company_id=company.id,
            type="transfer",
            status="FAILED",
            idempotency_key=idempotency_key,
            metadata_json=f'{{"error":"{reason}"}}',
        )
        db.add(txn)
        db.commit()
        db.refresh(txn)
        return txn
