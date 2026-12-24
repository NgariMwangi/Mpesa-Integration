"""Store untrusted C2B notifications for later verification. No ledger credit occurs here."""
import re
from decimal import Decimal, InvalidOperation
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func
from database import DepositCandidate, Organization, TenantDeposit, TenantEntry


def record_candidate(db, body):
    receipt = body.get("TransID")
    reference = body.get("BillRefNumber")
    if not isinstance(receipt, str) or not re.fullmatch(r"[A-Za-z0-9]{1,128}", receipt):
        return
    if not isinstance(reference, str) or len(reference.strip()) > 128:
        return
    receipt, reference = receipt.upper(), reference.strip().upper()
    try:
        raw_amount = body.get("TransAmount")
        if isinstance(raw_amount, bool):
            raise ValueError()
        amount = Decimal(str(raw_amount)) * 100
        if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value() or amount > 9223372036854775807:
            raise ValueError()
        cents = int(amount)
    except (InvalidOperation, ValueError, TypeError):
        cents = None
    existing = db.query(DepositCandidate).filter_by(receipt=receipt).first()
    if existing:
        if existing.account_reference != reference or existing.amount_cents != cents:
            if existing.status != "CREDITED":
                existing.status, existing.reason = "REVIEW", "Conflicting notifications for this receipt"
                db.commit()
        return
    matches = [org for org in db.query(Organization).all()
               if reference.startswith(org.prefix) and len(reference) > len(org.prefix)
               and reference[len(org.prefix):].lstrip("-")]
    credited = db.query(TenantDeposit).filter_by(receipt=receipt).first()
    if credited:
        status, reason, org_id = "CREDITED", None, credited.organization_id
    elif cents is None:
        status, reason, org_id = "REVIEW", "Invalid amount", None
    elif len(matches) != 1:
        status, reason, org_id = "REVIEW", "Unmatched or ambiguous organization reference", None
    else:
        status, reason, org_id = "PENDING", "Awaiting independent verification", matches[0].id
    db.add(DepositCandidate(receipt=receipt, account_reference=reference, amount_cents=cents,
                            organization_id=org_id, status=status, reason=reason))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # A concurrent notification might have won the unique receipt race.
        # Re-read it to detect conflicting data rather than silently accepting it.
        if db.query(DepositCandidate).filter_by(receipt=receipt).first() is None:
            raise
        record_candidate(db, body)


def credit_test_status_result(db, receipt):
    """Testing only: a successful, unauthenticated status callback triggers credit."""
    if not isinstance(receipt, str) or not re.fullmatch(r"[A-Za-z0-9]{1,128}", receipt):
        return
    receipt = receipt.upper()
    candidate = db.query(DepositCandidate).filter_by(receipt=receipt).with_for_update().first()
    if not candidate or candidate.status != "PENDING" or not candidate.organization_id or not candidate.amount_cents:
        return
    org = db.query(Organization).filter_by(id=candidate.organization_id).with_for_update().first()
    matches = [item for item in db.query(Organization).all()
               if candidate.account_reference.startswith(item.prefix)
               and len(candidate.account_reference) > len(item.prefix)
               and candidate.account_reference[len(item.prefix):].lstrip("-")]
    if not org or len(matches) != 1 or matches[0].id != org.id:
        candidate.status, candidate.reason = "REVIEW", "Unmatched or ambiguous organization reference"
        db.commit()
        return
    existing = db.query(TenantDeposit).filter(func.upper(TenantDeposit.receipt) == receipt).first()
    if existing:
        if existing.organization_id == org.id and existing.amount_cents == candidate.amount_cents:
            candidate.status, candidate.reason = "CREDITED", None
        else:
            candidate.status, candidate.reason = "REVIEW", "Receipt already assigned to another deposit"
        db.commit()
        return
    db.add(TenantDeposit(organization_id=org.id, receipt=receipt, amount_cents=candidate.amount_cents,
                         account_reference=candidate.account_reference, status="TEST_UNVERIFIED"))
    db.add(TenantEntry(organization_id=org.id, kind="DEPOSIT", amount_cents=candidate.amount_cents, reference=receipt))
    candidate.status, candidate.reason = "CREDITED", None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
