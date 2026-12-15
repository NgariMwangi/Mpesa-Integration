from utils import authenticator, base_url, callback_url, request_json, required_setting


def query_transaction_status(transaction_id):
    payload = {
        "Initiator": required_setting("INITIATOR_NAME"),
        "SecurityCredential": required_setting("SECURITY_CREDENTIAL"),
        "CommandID": "TransactionStatusQuery",
        "TransactionID": transaction_id,
        "PartyA": required_setting("BUSINESS_SHORTCODE"),
        "IdentifierType": "4",
        "ResultURL": callback_url("RESULT_URL"),
        "QueueTimeOutURL": callback_url("TIMEOUT_URL"),
        "Remarks": "Transaction status query",
        "Occasion": "Query",
    }
    return request_json("POST", base_url + "mpesa/transactionstatus/v1/query",
                        headers={"Authorization": f"Bearer {authenticator()}"}, json=payload)
