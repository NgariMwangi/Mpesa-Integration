"""Store untrusted C2B notifications for later verification. No ledger credit occurs here."""
import re
from decimal import Decimal, InvalidOperation
from sqlalchemy.exc import IntegrityError
from database import DepositCandidate, Organization, TenantDeposit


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
