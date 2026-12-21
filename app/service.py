"""Application service: the operations the web page (and the tests) call."""
import shutil
from datetime import datetime, timezone
from pathlib import Path

from app import audit, config, store
from app.agents.supervisor import Supervisor
from app.context import CaseContext, get_kb
from app.erp import db as erp_db
from app.mcp_client import ToolRefused, get_client
from app.rbac import ROLES, PermissionDenied, require
from app.security import make_token

_supervisor = None


def init() -> None:
    """Create/seed the mock ERP, load the knowledge base and start the ERP MCP server."""
    erp_db.init()
    get_kb()
    get_client()


def reset() -> None:
    """Wipe cases, audit log and ERP changes (back to the seeded mock data)."""
    store.reset()
    erp_db.init(force=True)
    shutil.rmtree(config.UPLOAD_DIR, ignore_errors=True)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _sup() -> Supervisor:
    global _supervisor
    if _supervisor is None:
        _supervisor = Supervisor()
    return _supervisor


def check_role(role: str) -> None:
    if role not in ROLES:
        raise PermissionDenied(f"Unknown role '{role}'.")


def analyze_file(path: Path, filename: str, role: str, actor: str) -> dict:
    check_role(role)
    case_id = store.new_case_id()
    ctx = CaseContext(case_id, role, actor)
    try:
        require(role, "case.analyze")
    except PermissionDenied as e:
        ctx.log("denied", "System", f"Upload refused: {e}")
        raise
    ctx.log("system", "System", f"Invoice '{filename}' uploaded", {"filename": filename})
    # keep a copy of the upload under the case id
    dest = config.UPLOAD_DIR / f"{case_id}{Path(filename).suffix.lower()}"
    shutil.copyfile(path, dest)
    try:
        case = _sup().process(ctx, dest, filename)
    except Exception as e:                      # never lose a case silently
        ctx.log("system", "System", f"Processing failed: {type(e).__name__}: {e}")
        case = {"id": case_id, "filename": filename, "role": role, "actor": actor, "verdict": "NEEDS_REVIEW",
                "status": "no_action", "fingerprint": None, "invoice_number": None, "checks": [],
                "line_results": [], "citations": [], "steps": ctx.steps, "proposed_change": None,
                "summary": f"NEEDS REVIEW: the invoice could not be processed ({type(e).__name__}: {e}).",
                "extraction": {}, "exceptions": {"summary": "Processing error", "reasons": [
                    {"kind": "incomplete", "cites": [], "text": f"Processing error: {e}"}], "next_steps": []}}
    case["created_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.save(case)
    return case


def decide(case_id: str, decision: str, role: str, actor: str) -> dict:
    """A human approves or rejects the change the agents proposed."""
    check_role(role)
    case = store.get(case_id)
    if not case:
        raise LookupError(f"Case {case_id} not found.")
    ctx = CaseContext(case_id, role, actor)
    try:
        require(role, "case.approve")
    except PermissionDenied as e:
        ctx.log("denied", "Approval", f"{actor} ({role}) tried to {decision} - refused: {e}")
        raise
    if case["status"] != "awaiting_approval":
        raise ValueError(f"Case {case_id} is not waiting for approval (status: {case['status']}).")
    change = case["proposed_change"]
    if decision == "reject":
        case["status"] = "rejected"
        case["decision"] = {"decision": "rejected", "by": actor, "role": role,
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        ctx.log("approval", "Approval", f"{actor} ({role}) REJECTED the proposed ERP change",
                {"proposed_change": change})
    elif decision == "approve":
        ctx.log("approval", "Approval", f"{actor} ({role}) APPROVED: {change['label']}", {"proposed_change": change})
        ext = case["extraction"]
        invoice = {"supplier_id": change["supplier_id"], "invoice_number": ext["invoice_number"],
                   "invoice_date": ext.get("invoice_date"), "po_number": ext.get("po_number"),
                   "subtotal": ext.get("subtotal"), "tax": ext.get("tax"), "total": ext.get("total"),
                   "status_reason": case["summary"][:300], "lines": ext["lines"]}
        token = make_token(case_id, f"create_invoice:{change['status']}", actor)
        try:
            res = ctx.tool("Approval", "create_invoice", actor=actor, approval_token=token, case_id=case_id,
                           status=change["status"], invoice=invoice)
        except ToolRefused as e:
            raise PermissionDenied(str(e))
        case["status"] = "approved" if change["status"] == "approved" else "on_hold_recorded"
        case["decision"] = {"decision": "approved", "by": actor, "role": role, "erp_invoice_id": res["invoice_id"],
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    else:
        raise ValueError("decision must be 'approve' or 'reject'")
    store.save(case)
    return case


def erp_overview(role: str, actor: str) -> dict:
    check_role(role)
    ctx = CaseContext("", role, actor)
    return {"purchase_orders": ctx.tool("ERP viewer", "list_purchase_orders")["purchase_orders"],
            "invoices": ctx.tool("ERP viewer", "list_invoices")["invoices"]}
