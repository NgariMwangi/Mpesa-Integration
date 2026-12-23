import logging
import os
import secrets
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.exc import IntegrityError

from database import Base, StkPushTransaction, Transaction, B2CPayout, BalanceQuery
from query import query_transaction_status
from deposit_intake import record_candidate
from schema import STKPushPayload, B2CPayoutPayload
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


@app.get("/health", tags=["Health"])
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Database health check failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}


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
    record_candidate(db, body)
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


# Payout initiation uses a separate credential from the collection API.
def require_b2c_key(x_b2c_api_key: str = Header(default="")):
    configured = required_setting("B2C_API_KEY")
    if not secrets.compare_digest(x_b2c_api_key, configured):
        raise HTTPException(status_code=401, detail="Invalid B2C API key")


def payout_data(payout):
    return {"id": payout.id, "idempotency_key": payout.idempotency_key,
            "originator_conversation_id": payout.originator_conversation_id,
            "conversation_id": payout.conversation_id, "phone_number": payout.phone_number,
            "amount": payout.amount, "command_id": payout.command_id, "remarks": payout.remarks,
            "status": payout.status, "result_code": payout.result_code,
            "result_desc": payout.result_desc, "receipt_number": payout.receipt_number,
            "created_at": payout.created_at, "updated_at": payout.updated_at}


@app.post("/b2c", dependencies=[Depends(require_b2c_key)], tags=["B2C"])
def initiate_b2c(payload: B2CPayoutPayload, idempotency_key: str = Header(..., min_length=1, max_length=128),
                 db: Session = Depends(get_db)):
    if os.getenv("B2C_ENABLED", "false").lower() != "true":
        raise HTTPException(status_code=503, detail="B2C payouts are disabled")
    try:
        limit = int(required_setting("B2C_MAX_AMOUNT"))
    except ValueError:
        raise HTTPException(status_code=503, detail="Invalid B2C_MAX_AMOUNT")
    if limit <= 0 or payload.amount > limit:
        raise HTTPException(status_code=400, detail="Payout exceeds configured limit")
    # Validate all configuration before reserving an idempotency key.
    shortcode = required_setting("BUSINESS_SHORTCODE")
    initiator = required_setting("INITIATOR_NAME")
    credential = required_setting("SECURITY_CREDENTIAL")
    result_url = callback_url("B2C_RESULT_URL")
    timeout_url = callback_url("B2C_TIMEOUT_URL")
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="Idempotency-Key cannot be blank")

    def existing_response(existing):
        if (existing.phone_number, existing.amount, existing.command_id, existing.remarks) != (payload.phone_number, payload.amount, payload.command_id, payload.remarks):
            raise HTTPException(status_code=409, detail="Idempotency-Key already used for a different payout")
        return payout_data(existing)

    existing = db.query(B2CPayout).filter_by(idempotency_key=key).first()
    if existing:
        return existing_response(existing)
    payout = B2CPayout(idempotency_key=key, originator_conversation_id=uuid.uuid4().hex,
                       phone_number=payload.phone_number, amount=payload.amount,
                       command_id=payload.command_id, remarks=payload.remarks, status="SUBMITTING")
    db.add(payout)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(B2CPayout).filter_by(idempotency_key=key).first()
        if existing:
            return existing_response(existing)
        raise
    payout_id, origin = payout.id, payout.originator_conversation_id
    body = {"OriginatorConversationID": origin, "InitiatorName": initiator,
            "SecurityCredential": credential, "CommandID": payload.command_id,
            "Amount": payload.amount, "PartyA": shortcode, "PartyB": payload.phone_number,
            "Remarks": payload.remarks, "QueueTimeOutURL": timeout_url, "ResultURL": result_url,
            "Occasion": ""}
    try:
        token = authenticator()
    except HTTPException:
        # Authentication failed before any payment request was sent.
        db.query(B2CPayout).filter_by(id=payout_id, status="SUBMITTING").update({"status": "NOT_SUBMITTED"})
        db.commit()
        raise HTTPException(status_code=502, detail="B2C authentication failed; payout was not submitted. Use a new key after correcting the issue.")
    try:
        response = request_json("POST", base_url + "mpesa/b2c/v3/paymentrequest",
                                headers={"Authorization": f"Bearer {token}"}, json=body)
        # Any ambiguous response must be reconciled; never automatically retry a payout.
        if str(response.get("ResponseCode")) != "0" or not response.get("ConversationID"):
            raise ValueError("B2C response was not a complete acceptance")
        returned_origin = response.get("OriginatorConversationID")
        if returned_origin and returned_origin != origin:
            raise ValueError("B2C response originator ID did not match")
    except (HTTPException, ValueError):
        db.query(B2CPayout).filter_by(id=payout_id, status="SUBMITTING").update({"status": "UNKNOWN"})
        db.commit()
        raise HTTPException(status_code=502, detail="B2C outcome unknown. Check payout using the same Idempotency-Key and reconcile before retrying.")
    db.query(B2CPayout).filter_by(id=payout_id, status="SUBMITTING").update({
        "status": "PENDING", "conversation_id": str(response["ConversationID"])})
    db.commit()
    db.expire_all()
    return payout_data(db.query(B2CPayout).filter_by(id=payout_id).one())


@app.get("/b2c/{idempotency_key}", dependencies=[Depends(require_b2c_key)], tags=["B2C"])
def get_b2c(idempotency_key: str, db: Session = Depends(get_db)):
    payout = db.query(B2CPayout).filter_by(idempotency_key=idempotency_key).first()
    if not payout:
        raise HTTPException(status_code=404, detail="Payout not found")
    return payout_data(payout)


def b2c_callback_result(body, db, timeout=False):
    if not isinstance(body, dict) or not isinstance(body.get("Result"), dict):
        raise HTTPException(status_code=400, detail="Invalid B2C callback")
    result = body["Result"]
    origin = result.get("OriginatorConversationID")
    if not isinstance(origin, str) or not origin:
        raise HTTPException(status_code=400, detail="Missing B2C originator ID")
    payout = db.query(B2CPayout).filter_by(originator_conversation_id=origin).with_for_update().first()
    if not payout:
        raise HTTPException(status_code=404, detail="B2C payout not found")
    conversation = result.get("ConversationID")
    if payout.conversation_id and conversation and payout.conversation_id != conversation:
        raise HTTPException(status_code=409, detail="B2C conversation ID mismatch")
    if timeout:
        if payout.status not in ("SUCCESS", "FAILED"):
            payout.status = "UNKNOWN"
    else:
        code = result.get("ResultCode")
        if isinstance(code, bool) or not isinstance(code, int):
            raise HTTPException(status_code=400, detail="Invalid B2C result code")
        new_status = "SUCCESS" if code == 0 else "FAILED"
        if payout.status in ("SUCCESS", "FAILED") and payout.status != new_status:
            raise HTTPException(status_code=409, detail="Conflicting B2C result")
        payout.status = new_status
        payout.result_code = code
        payout.result_desc = str(result.get("ResultDesc") or "")[:500]
        if conversation:
            payout.conversation_id = str(conversation)
        receipt = result.get("TransactionID")
        if receipt:
            payout.receipt_number = str(receipt)[:128]
    db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/b2c/result", tags=["B2C"])
async def b2c_result(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid B2C callback")
    return b2c_callback_result(body, db)


@app.post("/b2c/timeout", tags=["B2C"])
async def b2c_timeout(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid B2C callback")
    return b2c_callback_result(body, db, timeout=True)


def balance_data(query):
    return {"query_id": query.id, "status": query.status,
            "originator_conversation_id": query.originator_conversation_id,
            "conversation_id": query.conversation_id, "result_code": query.result_code,
            "result_desc": query.result_desc, "account_balance": query.account_balance,
            "created_at": query.created_at, "updated_at": query.updated_at}


def balance_callback_address(setting, query_id):
    base = callback_url(setting)
    parsed = urlsplit(base)
    if parsed.query or parsed.fragment:
        raise HTTPException(status_code=503, detail=f"{setting} must not contain a query or fragment")
    return base.rstrip("/") + "/" + query_id


@app.post("/balance", dependencies=[Depends(require_b2c_key)], tags=["Balance"], status_code=202)
def request_balance(db: Session = Depends(get_db)):
    shortcode = required_setting("BUSINESS_SHORTCODE")
    initiator = required_setting("INITIATOR_NAME")
    credential = required_setting("SECURITY_CREDENTIAL")
    query_id = uuid.uuid4().hex
    result_url = balance_callback_address("BALANCE_RESULT_URL", query_id)
    timeout_url = balance_callback_address("BALANCE_TIMEOUT_URL", query_id)
    query = BalanceQuery(id=query_id, status="SUBMITTING")
    db.add(query)
    db.commit()
    body = {"Initiator": initiator, "SecurityCredential": credential, "CommandID": "AccountBalance",
            "PartyA": shortcode, "IdentifierType": "4", "Remarks": "Account balance query",
            "QueueTimeOutURL": timeout_url, "ResultURL": result_url}
    try:
        token = authenticator()
        response = request_json("POST", base_url + "mpesa/accountbalance/v1/query",
            headers={"Authorization": f"Bearer {token}"}, json=body)
        if str(response.get("ResponseCode")) != "0" or not response.get("ConversationID"):
            raise ValueError("Invalid balance response")
    except (HTTPException, ValueError) as exc:
        db.query(BalanceQuery).filter_by(id=query_id, status="SUBMITTING").update({"status": "UNKNOWN"})
        db.commit()
        raise HTTPException(status_code=502, detail=f"Balance request failed or outcome unknown; query ID: {query_id}") from exc
    # A callback can arrive before this synchronous response; do not overwrite it.
    db.query(BalanceQuery).filter_by(id=query_id, status="SUBMITTING").update({
        "status": "PENDING", "conversation_id": str(response["ConversationID"]),
        "originator_conversation_id": str(response.get("OriginatorConversationID") or "") or None})
    db.commit()
    db.expire_all()
    return balance_data(db.query(BalanceQuery).filter_by(id=query_id).one())


@app.get("/balance/{query_id}", dependencies=[Depends(require_b2c_key)], tags=["Balance"])
def get_balance_query(query_id: str, db: Session = Depends(get_db)):
    query = db.query(BalanceQuery).filter_by(id=query_id).first()
    if not query:
        raise HTTPException(status_code=404, detail="Balance query not found")
    return balance_data(query)


def update_balance_callback(query_id, body, db, timeout=False):
    if not isinstance(body, dict) or not isinstance(body.get("Result"), dict):
        raise HTTPException(status_code=400, detail="Invalid balance callback")
    result = body["Result"]
    query = db.query(BalanceQuery).filter_by(id=query_id).with_for_update().first()
    if not query:
        raise HTTPException(status_code=404, detail="Balance query not found")
    conversation = result.get("ConversationID")
    if query.conversation_id and conversation and query.conversation_id != conversation:
        raise HTTPException(status_code=409, detail="Balance conversation ID mismatch")
    if timeout:
        if query.status not in ("SUCCESS", "FAILED", "INCOMPLETE"):
            query.status = "UNKNOWN"
    else:
        code = result.get("ResultCode")
        if isinstance(code, bool) or not isinstance(code, int):
            raise HTTPException(status_code=400, detail="Invalid balance result code")
        if query.status in ("SUCCESS", "FAILED", "INCOMPLETE"):
            if query.result_code != code:
                raise HTTPException(status_code=409, detail="Conflicting balance result")
            return {"ResultCode": 0, "ResultDesc": "Accepted"}
        params = result.get("ResultParameters") or {}
        if not isinstance(params, dict) or not isinstance(params.get("ResultParameter", []), list):
            raise HTTPException(status_code=400, detail="Invalid balance result parameters")
        entries = params.get("ResultParameter", [])
        balances = [item.get("Value") for item in entries if isinstance(item, dict) and item.get("Key") == "AccountBalance"]
        balance = balances[0] if balances else None
        query.status = "FAILED" if code != 0 else ("SUCCESS" if isinstance(balance, str) and balance else "INCOMPLETE")
        query.result_code = code
        query.result_desc = str(result.get("ResultDesc") or "")[:500]
        if query.status == "SUCCESS":
            query.account_balance = balance[:4000]
        if conversation:
            query.conversation_id = str(conversation)[:128]
        origin = result.get("OriginatorConversationID")
        if origin:
            query.originator_conversation_id = str(origin)[:128]
    db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@app.post("/balance/result/{query_id}", tags=["Balance"])
async def balance_result(query_id: str, request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid balance callback")
    return update_balance_callback(query_id, body, db)


@app.post("/balance/timeout/{query_id}", tags=["Balance"])
async def balance_timeout(query_id: str, request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid balance callback")
    return update_balance_callback(query_id, body, db, timeout=True)


from tenant import create_tenant_router
app.include_router(create_tenant_router(get_db))
