"""Case store: one row per uploaded invoice with the full analysis result as JSON."""
import json
from datetime import datetime, timezone

from app.audit import app_db


def new_case_id() -> str:
    with app_db() as c:
        n = c.execute("SELECT COUNT(*) FROM cases").fetchone()[0] + 1
    return f"C-{n:04d}"


def save(case: dict) -> None:
    with app_db() as c:
        c.execute(
            "INSERT OR REPLACE INTO cases (id, created_at, filename, fingerprint, role, actor,"
            " supplier_id, invoice_number, verdict, status, data) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (case["id"], case.get("created_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
             case.get("filename"), case.get("fingerprint"), case.get("role"), case.get("actor"),
             case.get("supplier_id"), case.get("invoice_number"), case.get("verdict"),
             case.get("status"), json.dumps(case, default=str)))


def get(case_id: str):
    with app_db() as c:
        r = c.execute("SELECT data FROM cases WHERE id=?", (case_id,)).fetchone()
    return json.loads(r[0]) if r else None


def list_cases() -> list[dict]:
    with app_db() as c:
        rows = c.execute("SELECT id, created_at, filename, invoice_number, verdict, status "
                         "FROM cases ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def find_prior(supplier_id: str, invoice_number: str, fingerprint: str, exclude: str):
    """Earlier cases that may be the same invoice. Unreadable cases and rejected ones don't count."""
    with app_db() as c:
        rows = c.execute(
            "SELECT id, filename, invoice_number, verdict, status, fingerprint, supplier_id FROM cases "
            "WHERE id != ? AND verdict NOT IN ('NEEDS_REVIEW') AND status NOT IN ('rejected')",
            (exclude,)).fetchall()
    hits = []
    for r in rows:
        same_file = bool(fingerprint) and r["fingerprint"] == fingerprint
        same_number = bool(invoice_number) and r["invoice_number"] == invoice_number \
            and (not supplier_id or r["supplier_id"] == supplier_id)
        if same_file or same_number:
            hits.append({**dict(r), "same_file": same_file, "same_number": same_number})
    return hits


def reset() -> None:
    with app_db() as c:
        c.execute("DELETE FROM cases")
        c.execute("DELETE FROM audit")
