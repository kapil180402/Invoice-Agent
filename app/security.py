"""Approval tokens.

Agents can *propose* a change to the ERP but cannot make it. A write tool on the ERP MCP
server only runs if it receives a token that proves a human with the Manager role clicked
'Approve' on the page for exactly this case and this action.
"""
import hashlib
import hmac

from app.config import get_secret


def make_token(case_id: str, action: str, approver: str) -> str:
    msg = f"{case_id}|{action}|{approver}".encode()
    return hmac.new(get_secret(), msg, hashlib.sha256).hexdigest()


def verify_token(token: str, case_id: str, action: str, approver: str) -> bool:
    if not token:
        return False
    return hmac.compare_digest(token, make_token(case_id, action, approver))
