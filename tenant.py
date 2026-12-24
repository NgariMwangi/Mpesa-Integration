"""Tenant management and provisional ledger. Payouts are reserved, not transmitted."""
import hashlib
import os
import secrets
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing_extensions import Annotated

from database import Organization, FeeBand, TenantEntry, TenantDeposit, TenantPayout, Transaction, DepositCandidate


def statement_entries(db, org_id, limit, offset, start_date=None, end_date=None):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "Start date must be on or before end date")
    # Calculate balances over the complete ledger before applying pagination.
    running = db.query(TenantEntry.id.label("entry_id"),
        func.sum(TenantEntry.amount_cents).over(order_by=TenantEntry.id).label("balance_cents")
    ).filter(TenantEntry.organization_id == org_id).subquery()
    provider_times = db.query(func.upper(Transaction.transaction_number).label("receipt"),
        func.count(Transaction.id).label("matches"), func.max(Transaction.trans_time).label("trans_time")
    ).group_by(func.upper(Transaction.transaction_number)).subquery()
    if db.bind.dialect.name == "sqlite":
        posted_at = func.strftime("%Y%m%d%H%M%S", func.datetime(TenantEntry.created_at, "+3 hours"))
    else:
        posted_at = func.to_char(TenantEntry.created_at + timedelta(hours=3), "YYYYMMDDHH24MISS")
    sort_time = case((
        (TenantEntry.kind == "DEPOSIT") & (provider_times.c.matches == 1) &
        (func.length(provider_times.c.trans_time) == 14), provider_times.c.trans_time
    ), else_=posted_at)
    query = db.query(TenantEntry, running.c.balance_cents).join(
        running, TenantEntry.id == running.c.entry_id
    ).outerjoin(provider_times, (TenantEntry.kind == "DEPOSIT") &
        (func.upper(TenantEntry.reference) == provider_times.c.receipt))
    if start_date:
        query = query.filter(sort_time >= start_date.strftime("%Y%m%d") + "000000")
    if end_date:
        query = query.filter(sort_time <= end_date.strftime("%Y%m%d") + "235959")
    rows = query.order_by(sort_time.desc(), TenantEntry.id.desc()).offset(offset).limit(limit).all()
    receipts = {entry.reference.upper() for entry, _ in rows if entry.kind == "DEPOSIT"}
    transactions = {}
    if receipts:
        for transaction in db.query(Transaction).filter(func.upper(Transaction.transaction_number).in_(receipts)).all():
            key = transaction.transaction_number.upper()
            transactions.setdefault(key, []).append(transaction)
    result = []
    for entry, running_balance in rows:
        transaction_at = None
        candidates = transactions.get(entry.reference.upper(), []) if entry.kind == "DEPOSIT" else []
        transaction = candidates[0] if len(candidates) == 1 else None
        if transaction:
            try:
                transaction_at = datetime.strptime(transaction.trans_time, "%Y%m%d%H%M%S").replace(
                    tzinfo=timezone(timedelta(hours=3))).isoformat()
            except (ValueError, TypeError):
                pass
        result.append({"id": entry.id, "kind": entry.kind, "amount_cents": entry.amount_cents,
                       "reference": entry.reference, "created_at": entry.created_at,
                       "transaction_at": transaction_at, "balance_cents": int(running_balance),
                       "full_name": transaction.full_name if transaction else None,
                       "phone_number": transaction.phone_number if transaction else None})
    return result


# Safaricom B2C registered-user business tariff, published tariff form, first table.
# KES 10 minimum reflects Safaricom's documented B2C transaction minimum.
SAFARICOM_B2C_SOURCE = "https://www.safaricom.co.ke/images/Downloads/M-PESA-BULK-PAYMENT-TARIFF-FORM.pdf"
SAFARICOM_B2C_REGISTERED_KES = (
    (10, 49, 0), (50, 100, 0), (101, 500, 5), (501, 1000, 5),
    (1001, 1500, 5), (1501, 2500, 9), (2501, 3500, 9),
    (3501, 5000, 9), (5001, 7500, 11), (7501, 10000, 11),
    (10001, 15000, 11), (15001, 20000, 11), (20001, 25000, 13),
    (25001, 30000, 13), (30001, 35000, 13), (35001, 40000, 13),
    (40001, 45000, 13), (45001, 50000, 13), (50001, 70000, 13),
    (70001, 250000, 13),
)


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


class OrgInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    prefix: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z0-9]{2,10}$")]


class BandInput(BaseModel):
    min_cents: int = Field(ge=1, strict=True)
    max_cents: int = Field(ge=1, strict=True)
    fee_cents: int = Field(ge=0, strict=True)


class DepositInput(BaseModel):
    receipt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class PayoutInput(BaseModel):
    phone_number: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^254[0-9]{9}$")]
    amount_cents: int = Field(gt=0, multiple_of=100, strict=True)
    idempotency_key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


def create_tenant_router(get_db):
    router = APIRouter(prefix="/v1", tags=["Organizations"])

    def admin(x_admin_key: str = Header(default="")):
        expected = os.getenv("ADMIN_API_KEY", "").strip()
        if not expected:
            raise HTTPException(503, "ADMIN_API_KEY is not configured")
        if not secrets.compare_digest(x_admin_key, expected):
            raise HTTPException(401, "Invalid administrator key")

    def get_org(x_api_key: str = Header(default=""), db: Session = Depends(get_db)):
        if not x_api_key:
            raise HTTPException(401, "Missing organization key")
        key_hash = digest(x_api_key)
        org = db.query(Organization).filter((Organization.c2b_key_hash == key_hash) | (Organization.b2c_key_hash == key_hash)).first()
        if not org:
            raise HTTPException(401, "Invalid organization key")
        return org, "c2b" if secrets.compare_digest(org.c2b_key_hash, key_hash) else "b2c"

    def balance(db, org_id):
        return int(db.query(func.coalesce(func.sum(TenantEntry.amount_cents), 0)).filter(TenantEntry.organization_id == org_id).scalar())

    def fee(db, org_id, amount):
        matches = db.query(FeeBand).filter(FeeBand.organization_id == org_id, FeeBand.min_cents <= amount, FeeBand.max_cents >= amount).all()
        if len(matches) != 1:
            raise HTTPException(409, "A matching fee band is required")
        return matches[0].fee_cents

    def org_data(org):
        return {"id": org.id, "name": org.name, "prefix": org.prefix}

    @router.post("/organizations", dependencies=[Depends(admin)], status_code=201)
    def create_org(payload: OrgInput, db: Session = Depends(get_db)):
        c2b, b2c = "c2b_" + secrets.token_urlsafe(32), "b2c_" + secrets.token_urlsafe(32)
        org = Organization(name=payload.name, prefix=payload.prefix, c2b_key_hash=digest(c2b), b2c_key_hash=digest(b2c))
        db.add(org)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Organization prefix already exists")
        return {**org_data(org), "c2b_api_key": c2b, "b2c_api_key": b2c}

    @router.get("/organizations", dependencies=[Depends(admin)])
    def list_orgs(db: Session = Depends(get_db)):
        return [org_data(x) for x in db.query(Organization).order_by(Organization.id).all()]

    @router.get("/me")
    def me(auth=Depends(get_org)):
        org, role = auth
        return {**org_data(org), "key_type": role}

    @router.get("/fees/presets/safaricom-b2c", dependencies=[Depends(admin)])
    def safaricom_b2c_preset():
        return {
            "name": "B2C payments to registered M-Pesa users (business charge)",
            "source": SAFARICOM_B2C_SOURCE,
            "note": "Reference tariff; confirm your shortcode's actual tariff before saving. Excludes withdrawal charges and other recipient networks.",
            "bands": [{"min_cents": low * 100, "max_cents": high * 100, "fee_cents": fee * 100}
                      for low, high, fee in SAFARICOM_B2C_REGISTERED_KES],
        }

    @router.put("/fees/{scope}", dependencies=[Depends(admin)])
    def set_fees(scope: str, bands: list[BandInput], db: Session = Depends(get_db)):
        if scope == "safaricom":
            org_id = None
        elif scope.isdigit() and int(scope) > 0:
            org_id = int(scope)
            if not db.query(Organization).filter_by(id=org_id).first():
                raise HTTPException(404, "Organization not found")
        else:
            raise HTTPException(400, "Invalid fee scope")
        if not bands:
            raise HTTPException(422, "At least one fee band is required")
        ordered = sorted(bands, key=lambda x: x.min_cents)
        if any(x.max_cents < x.min_cents for x in ordered) or any(a.max_cents >= b.min_cents for a, b in zip(ordered, ordered[1:])):
            raise HTTPException(422, "Fee ranges must be valid and non-overlapping")
        db.query(FeeBand).filter(FeeBand.organization_id == org_id).delete(synchronize_session=False)
        db.add_all([FeeBand(organization_id=org_id, **b.model_dump()) for b in ordered])
        db.commit()
        return {"scope": scope, "bands": [b.model_dump() for b in ordered]}

    @router.get("/fees/{scope}", dependencies=[Depends(admin)])
    def get_fees(scope: str, db: Session = Depends(get_db)):
        if scope == "safaricom":
            org_id = None
        elif scope.isdigit() and int(scope) > 0:
            org_id = int(scope)
        else:
            raise HTTPException(400, "Invalid fee scope")
        return [{"min_cents": b.min_cents, "max_cents": b.max_cents, "fee_cents": b.fee_cents} for b in db.query(FeeBand).filter(FeeBand.organization_id == org_id).order_by(FeeBand.min_cents).all()]

    @router.post("/organizations/{org_id}/reconcile-deposit", dependencies=[Depends(admin)])
    def reconcile_deposit(org_id: int, payload: DepositInput, db: Session = Depends(get_db)):
        # The administrator must independently verify the receipt with M-Pesa before using this endpoint.
        org = db.query(Organization).filter_by(id=org_id).with_for_update().first()
        if not org:
            raise HTTPException(404, "Organization not found")
        existing = db.query(TenantDeposit).filter_by(receipt=payload.receipt).first()
        if existing:
            if existing.organization_id != org_id:
                raise HTTPException(409, "Receipt already assigned")
            return {"receipt": existing.receipt, "amount_cents": existing.amount_cents, "status": existing.status}
        matches = db.query(Transaction).filter_by(transaction_number=payload.receipt).all()
        if len(matches) != 1:
            raise HTTPException(409, "Receipt must match exactly one C2B confirmation")
        txn = matches[0]
        # A reference can use either PREFIX-123 or PREFIX123. Reject overlapping
        # matches: choosing a longer prefix could silently credit the wrong organization.
        reference = txn.account_reference.strip().upper()
        matches = [candidate for candidate in db.query(Organization).all()
                   if reference.startswith(candidate.prefix)
                   and len(reference) > len(candidate.prefix)
                   and reference[len(candidate.prefix):].lstrip("-")]
        if len(matches) > 1:
            raise HTTPException(409, "Payment reference matches multiple organization prefixes; review manually")
        if not matches or matches[0].id != org.id:
            raise HTTPException(409, "Payment reference does not match the organization prefix")
        try:
            amount = Decimal(str(txn.trans_amount)) * 100
            if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise HTTPException(409, "Invalid payment amount")
        amount_cents = int(amount)
        candidate = db.query(DepositCandidate).filter_by(receipt=payload.receipt.upper()).first()
        if candidate:
            candidate.status, candidate.reason, candidate.organization_id = "CREDITED", None, org_id
        db.add(TenantDeposit(organization_id=org_id, receipt=payload.receipt, amount_cents=amount_cents, account_reference=txn.account_reference))
        db.add(TenantEntry(organization_id=org_id, kind="DEPOSIT", amount_cents=amount_cents, reference=payload.receipt))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Receipt was already reconciled")
        return {"receipt": payload.receipt, "amount_cents": amount_cents, "status": "VERIFIED"}

    @router.get("/deposit-review", dependencies=[Depends(admin)])
    def deposit_review(limit: int = 50, offset: int = 0, db: Session = Depends(get_db)):
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Invalid pagination")
        items = db.query(DepositCandidate).filter(DepositCandidate.status.in_(("PENDING", "REVIEW"))).order_by(DepositCandidate.id.desc()).offset(offset).limit(limit).all()
        return [{"receipt": x.receipt, "account_reference": x.account_reference,
                 "amount_cents": x.amount_cents, "organization_id": x.organization_id,
                 "status": x.status, "reason": x.reason, "created_at": x.created_at} for x in items]

    @router.get("/organizations/{org_id}/statement", dependencies=[Depends(admin)])
    def organization_statement(org_id: int, limit: int = 51, offset: int = 0, start_date: date = None, end_date: date = None, db: Session = Depends(get_db)):
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Invalid pagination")
        org = db.query(Organization).filter_by(id=org_id).first()
        if not org:
            raise HTTPException(404, "Organization not found")
        entries = statement_entries(db, org_id, limit, offset, start_date, end_date)
        return {"organization": org_data(org), "available_cents": balance(db, org_id), "entries": entries}

    @router.get("/balance")
    def get_balance(auth=Depends(get_org), db: Session = Depends(get_db)):
        org, _ = auth
        return {"organization_id": org.id, "available_cents": balance(db, org.id), "currency": "KES"}

    @router.get("/ledger")
    def ledger(limit: int = 50, offset: int = 0, start_date: date = None, end_date: date = None, auth=Depends(get_org), db: Session = Depends(get_db)):
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Invalid pagination")
        org, _ = auth
        return statement_entries(db, org.id, limit, offset, start_date, end_date)

    @router.get("/deposits")
    def deposits(auth=Depends(get_org), db: Session = Depends(get_db)):
        org, role = auth
        if role != "c2b":
            raise HTTPException(403, "C2B key required")
        return [{"receipt": d.receipt, "amount_cents": d.amount_cents, "account_reference": d.account_reference, "status": d.status} for d in db.query(TenantDeposit).filter_by(organization_id=org.id).order_by(TenantDeposit.id.desc()).limit(100).all()]

    @router.get("/payout-quote")
    def quote(amount_cents: int, auth=Depends(get_org), db: Session = Depends(get_db)):
        org, role = auth
        if role != "b2c":
            raise HTTPException(403, "B2C key required")
        if amount_cents <= 0 or amount_cents % 100:
            raise HTTPException(422, "Amount must be a positive whole KES value in cents")
        provider, service = fee(db, None, amount_cents), fee(db, org.id, amount_cents)
        return {"amount_cents": amount_cents, "safaricom_fee_cents": provider, "organization_fee_cents": service, "total_cents": amount_cents + provider + service}

    @router.post("/payout-reservations", status_code=201)
    def reserve(payload: PayoutInput, auth=Depends(get_org), db: Session = Depends(get_db)):
        org, role = auth
        if role != "b2c":
            raise HTTPException(403, "B2C key required")
        if db.bind.dialect.name != "postgresql":
            raise HTTPException(503, "Payout reservations require PostgreSQL")
        org_id = org.id
        db.query(Organization).filter_by(id=org_id).with_for_update().one()
        existing = db.query(TenantPayout).filter_by(organization_id=org_id, idempotency_key=payload.idempotency_key).first()
        if existing:
            if existing.amount_cents != payload.amount_cents or existing.phone_number != payload.phone_number:
                raise HTTPException(409, "Idempotency key already used for another payout")
            return {"id": existing.id, "status": existing.status, "amount_cents": existing.amount_cents, "safaricom_fee_cents": existing.provider_fee_cents, "organization_fee_cents": existing.organization_fee_cents}
        provider, service = fee(db, None, payload.amount_cents), fee(db, org_id, payload.amount_cents)
        total = payload.amount_cents + provider + service
        if balance(db, org_id) < total:
            raise HTTPException(409, "Insufficient organization balance")
        payout = TenantPayout(organization_id=org_id, idempotency_key=payload.idempotency_key, phone_number=payload.phone_number, amount_cents=payload.amount_cents, provider_fee_cents=provider, organization_fee_cents=service)
        db.add(payout)
        db.flush()
        db.add(TenantEntry(organization_id=org_id, kind="PAYOUT_RESERVATION", amount_cents=-total, reference=str(payout.id)))
        db.commit()
        return {"id": payout.id, "status": payout.status, "amount_cents": payout.amount_cents, "safaricom_fee_cents": provider, "organization_fee_cents": service}

    @router.post("/organizations/{org_id}/payout-reservations/{payout_id}/release", dependencies=[Depends(admin)])
    def release_reservation(org_id: int, payout_id: int, db: Session = Depends(get_db)):
        # Reservations created by this module have not been submitted to Safaricom.
        if db.bind.dialect.name != "postgresql":
            raise HTTPException(503, "Payout releases require PostgreSQL")
        org = db.query(Organization).filter_by(id=org_id).with_for_update().first()
        if not org:
            raise HTTPException(404, "Organization not found")
        payout = db.query(TenantPayout).filter_by(id=payout_id, organization_id=org_id).first()
        if not payout:
            raise HTTPException(404, "Reservation not found")
        if payout.status == "RELEASED":
            return {"id": payout.id, "status": payout.status}
        if payout.status != "RESERVED":
            raise HTTPException(409, "Only unsubmitted reservations can be released")
        total = payout.amount_cents + payout.provider_fee_cents + payout.organization_fee_cents
        db.add(TenantEntry(organization_id=org_id, kind="PAYOUT_RELEASE", amount_cents=total, reference=str(payout.id)))
        payout.status = "RELEASED"
        db.commit()
        return {"id": payout.id, "status": payout.status}

    @router.get("/payout-reservations")
    def payouts(auth=Depends(get_org), db: Session = Depends(get_db)):
        org, role = auth
        if role != "b2c":
            raise HTTPException(403, "B2C key required")
        rows = db.query(TenantPayout).filter_by(organization_id=org.id).order_by(TenantPayout.id.desc()).limit(100).all()
        return [{"id": p.id, "status": p.status, "amount_cents": p.amount_cents, "safaricom_fee_cents": p.provider_fee_cents, "organization_fee_cents": p.organization_fee_cents} for p in rows]
    return router
