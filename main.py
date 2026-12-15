import logging
import os
import secrets
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from database import Base, StkPushTransaction, Transaction
from query import query_transaction_status
from schema import STKPushPayload
from utils import authenticator, base_url, callback_url, generate_password, get_timestamp, request_json, required_setting

load_dotenv()
logger = logging.getLogger(__name__)
database_url = os.getenv("DATABASE_URL")
if not database_url and os.getenv("DATABASE_HOST"):
    database_url = URL.create("postgresql+psycopg2", username=os.environ["DATABASE_USER"],
        password=os.environ["DATABASE_PASSWORD"], host=os.environ["DATABASE_HOST"],
        port=int(os.getenv("DATABASE_PORT", "5432")), database=os.environ["DATABASE_NAME"])
if not database_url:
    database_url = "sqlite:///./stk_push.db"
is_sqlite = str(database_url).startswith("sqlite")
engine = create_engine(database_url, connect_args={"check_same_thread": False} if is_sqlite else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_api_key(x_api_key: str = Header(default="")):
    configured = required_setting("API_KEY")
    if not secrets.compare_digest(x_api_key, configured):
        raise HTTPException(status_code=401, detail="Invalid API key")


app = FastAPI(title="M-Pesa Integration")


@app.on_event("startup")
def temporary_log_mpesa_configuration():
    if os.getenv("DEBUG_LOG_MPESA_CREDENTIALS", "false").lower() == "true":
        logger = logging.getLogger("uvicorn.error")
        logger.warning("TEMPORARY DEBUG: M-Pesa credentials will appear in logs. Disable immediately after checking.")
        for name in ("BASE_URL", "CONSUMER_KEY", "CONSUMER_SECRET", "BUSINESS_SHORTCODE", "PASS_KEY", "CALLBACK_URL"):
            logger.warning("M-Pesa configuration %s=%s", name, os.getenv(name, "<not set>"))



@app.post("/stkpush", dependencies=[Depends(require_api_key)])
def stk_push(payload: STKPushPayload, db: Session = Depends(get_db)):
    shortcode = required_setting("BUSINESS_SHORTCODE")
    timestamp = get_timestamp()
    body = {
        "BusinessShortCode": shortcode,
        "Password": generate_password(timestamp),
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": payload.amount,
        "PartyA": payload.phoneNumber,
        "PartyB": shortcode,
        "PhoneNumber": payload.phoneNumber,
        "CallBackURL": callback_url("CALLBACK_URL"),
        "AccountReference": payload.accountNumber,
        "TransactionDesc": payload.transactionDescription or "Payment",
    }
    data = request_json("POST", base_url + "mpesa/stkpush/v1/processrequest",
                        headers={"Authorization": f"Bearer {authenticator()}"}, json=body)
    if not data.get("MerchantRequestID") or not data.get("CheckoutRequestID"):
        logger.error("M-Pesa STK push response is missing request identifiers")
        raise HTTPException(status_code=502, detail="Invalid M-Pesa STK response")
    transaction = StkPushTransaction(merchant_request_id=data["MerchantRequestID"],
        checkout_request_id=data["CheckoutRequestID"], phone_number=payload.phoneNumber,
        amount=payload.amount, account_reference=payload.accountNumber)
    db.add(transaction)
    db.commit()
    return data


@app.post("/callbackurl")
async def mpesa_callback(request: Request, db: Session = Depends(get_db)):
    try:
        callback = (await request.json())["Body"]["stkCallback"]
        merchant_id = callback["MerchantRequestID"]
        checkout_id = callback["CheckoutRequestID"]
        result_code = callback["ResultCode"]
        result_desc = callback["ResultDesc"]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid STK callback")
    transaction = db.query(StkPushTransaction).filter_by(merchant_request_id=merchant_id, checkout_request_id=checkout_id).first()
    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")
    transaction.status = "Success" if result_code == 0 else "Failed"
    transaction.result_code = result_code
    transaction.result_desc = result_desc
    transaction.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/mpesa/c2b/registerurl", dependencies=[Depends(require_api_key)], tags=["C2B"])
def register_url():
    body = {"ShortCode": required_setting("BUSINESS_SHORTCODE"), "ResponseType": "Completed",
            "ConfirmationURL": callback_url("CONFIRMATION_URL"), "ValidationURL": callback_url("VALIDATION_URL")}
    return request_json("POST", base_url + "mpesa/c2b/v2/registerurl",
                        headers={"Authorization": f"Bearer {authenticator()}"}, json=body)


@app.post("/validationurl", tags=["C2B"])
async def validation_url(request: Request):
    await request.json()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/confirmationurl", tags=["C2B"])
async def confirmation_url(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
        trans_id = body["TransID"]
        amount = float(body["TransAmount"])
        trans_time = body["TransTime"]
        reference = body["BillRefNumber"]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid confirmation")
    name_parts = [str(body.get(field) or "").strip() for field in ("FirstName", "MiddleName", "LastName")]
    name_parts = [part for part in name_parts if part]
    full_name = " ".join(name_parts) if len(name_parts) > 1 else None
    phone = str(body.get("MSISDN") or "").strip() or None
    existing = db.query(Transaction).filter_by(transaction_number=trans_id).first()
    if not existing:
        db.add(Transaction(transaction_number=trans_id, trans_amount=amount, first_name=str(body.get("FirstName") or "").strip(),
                           full_name=full_name, phone_number=phone,
                           trans_time=str(trans_time), account_reference=reference))
        db.commit()
        if os.getenv("QUERY_C2B_STATUS", "false").lower() == "true":
            try:
                query_transaction_status(trans_id)
            except Exception:
                logger.exception("Transaction status query failed")
    else:
        # A repeated confirmation can fill in missing details without overwriting enriched data.
        if not existing.full_name and full_name:
            existing.full_name = full_name
        if not existing.phone_number and phone:
            existing.phone_number = phone
        db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/resulturl", tags=["C2B"])
async def result_url(request: Request, db: Session = Depends(get_db)):
    try:
        result = (await request.json())["Result"]
        if result["ResultCode"] == 0:
            values = {item["Key"]: item.get("Value") for item in result["ResultParameters"]["ResultParameter"]}
            transaction = db.query(Transaction).filter_by(transaction_number=values.get("ReceiptNo")).first()
            party = values.get("DebitPartyName") or ""
            if transaction and " - " in party:
                phone, name = (part.strip() for part in party.split(" - ", 1))
                if phone:
                    transaction.phone_number = phone
                if name:
                    print(name)
                    transaction.full_name = name
                db.commit()
            elif not transaction:
                logger.warning("M-Pesa status result did not match a stored C2B transaction")
            else:
                logger.warning("M-Pesa status result did not include a usable debit party name")
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid transaction status callback")
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/timeouturl", tags=["C2B"])
async def timeout_url(request: Request):
    await request.json()
    logger.warning("M-Pesa transaction status query timed out")
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


def transaction_data(db, account_reference=None):
    c2b = db.query(Transaction)
    stk = db.query(StkPushTransaction)
    if account_reference is not None:
        c2b = c2b.filter_by(account_reference=account_reference)
        stk = stk.filter_by(account_reference=account_reference)
    return {"transactions": [{"id": t.id, "account_reference": t.account_reference,
            "transaction_number": t.transaction_number, "trans_amount": t.trans_amount,
            "first_name": t.first_name, "phone_number": t.phone_number,
            "trans_time": t.trans_time, "full_name": t.full_name} for t in c2b.all()],
            "stk_push_transactions": [{"id": t.id, "account_reference": t.account_reference,
            "merchant_request_id": t.merchant_request_id, "checkout_request_id": t.checkout_request_id,
            "phone_number": t.phone_number, "amount": t.amount, "status": t.status,
            "result_code": t.result_code, "result_desc": t.result_desc} for t in stk.all()]}


@app.get("/transactions/{account_reference}", dependencies=[Depends(require_api_key)])
def get_transactions_by_account_reference(account_reference: str, db: Session = Depends(get_db)):
    return transaction_data(db, account_reference)


@app.get("/all", dependencies=[Depends(require_api_key)])
def get_transactions_all(db: Session = Depends(get_db)):
    return transaction_data(db)
