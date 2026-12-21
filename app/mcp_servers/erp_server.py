"""ERP MCP server (mock system of record).

Run by the app as a subprocess over stdio:  python -m app.mcp_servers.erp_server

Every tool takes the caller's `role`. Read tools need `erp.read`. Write tools need `erp.write`
(Manager) AND an approval token that proves a human approved exactly this action on the page.
"""
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.erp import db
from app.rbac import PermissionDenied, require as _require
from app.security import verify_token

mcp = MCPServer("erp")
db.init()

def require(role: str, permission: str) -> None:
    """Refuse (as a clean tool error the caller can read) when the role lacks the permission."""
    try:
        _require(role, permission)
    except PermissionDenied as e:
        raise ToolError(f"REFUSED: {e}") from None


VALID_STATUSES = {"approved", "on_hold", "rejected", "paid"}


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


def _invoice_with_lines(c, row) -> dict:
    inv = dict(row)
    inv["lines"] = _rows(c.execute(
        "SELECT line_no, item_code, description, qty, unit_price, line_total "
        "FROM invoice_lines WHERE invoice_id=? ORDER BY line_no", (inv["invoice_id"],)))
    return inv


# ----------------------------------------------------------------------------- read tools
@mcp.tool()
def list_suppliers(role: str) -> dict[str, Any]:
    """List all suppliers (id, name, payment terms, contact details)."""
    require(role, "erp.read")
    with db.connect() as c:
        return {"suppliers": _rows(c.execute("SELECT * FROM suppliers ORDER BY supplier_id"))}


@mcp.tool()
def get_supplier(role: str, supplier_id: str = "", name: str = "") -> dict[str, Any]:
    """Look up one supplier by id or by (part of) its name."""
    require(role, "erp.read")
    with db.connect() as c:
        if supplier_id:
            r = c.execute("SELECT * FROM suppliers WHERE supplier_id=?", (supplier_id,)).fetchone()
        elif name:
            r = c.execute("SELECT * FROM suppliers WHERE lower(name) LIKE ?",
                          (f"%{name.lower()}%",)).fetchone()
        else:
            r = None
        return {"found": r is not None, "supplier": dict(r) if r else None}


@mcp.tool()
def list_purchase_orders(role: str) -> dict[str, Any]:
    """List purchase order headers with their totals."""
    require(role, "erp.read")
    with db.connect() as c:
        rows = _rows(c.execute(
            "SELECT p.po_number, p.supplier_id, s.name AS supplier_name, p.po_date, "
            "ROUND(SUM(l.qty*l.unit_price),2) AS po_total, COUNT(l.line_no) AS lines "
            "FROM purchase_orders p JOIN suppliers s USING(supplier_id) "
            "JOIN po_lines l USING(po_number) GROUP BY p.po_number ORDER BY p.po_number"))
        return {"purchase_orders": rows}


@mcp.tool()
def get_purchase_order(role: str, po_number: str) -> dict[str, Any]:
    """Get a purchase order with all its lines (item, qty ordered, agreed unit price)."""
    require(role, "erp.read")
    with db.connect() as c:
        h = c.execute("SELECT * FROM purchase_orders WHERE po_number=?", (po_number,)).fetchone()
        if not h:
            return {"found": False, "po_number": po_number}
        lines = _rows(c.execute(
            "SELECT line_no, item_code, description, qty, unit_price FROM po_lines "
            "WHERE po_number=? ORDER BY line_no", (po_number,)))
        return {"found": True, "po": dict(h), "lines": lines}


@mcp.tool()
def get_goods_receipts(role: str, po_number: str) -> dict[str, Any]:
    """Goods receipts for a PO, plus the total quantity received per item."""
    require(role, "erp.read")
    with db.connect() as c:
        grs = _rows(c.execute("SELECT * FROM goods_receipts WHERE po_number=? ORDER BY gr_number",
                              (po_number,)))
        received: dict[str, float] = {}
        for g in grs:
            g["lines"] = _rows(c.execute(
                "SELECT item_code, qty_received FROM gr_lines WHERE gr_number=?", (g["gr_number"],)))
            for ln in g["lines"]:
                received[ln["item_code"]] = received.get(ln["item_code"], 0) + ln["qty_received"]
        return {"po_number": po_number, "receipts": grs, "received_by_item": received}


@mcp.tool()
def find_invoices(role: str, supplier_id: str = "", invoice_number: str = "",
                  po_number: str = "") -> dict[str, Any]:
    """Find invoice records by supplier, invoice number and/or PO (used for duplicate checks)."""
    require(role, "erp.read")
    q, args = "SELECT * FROM invoices WHERE 1=1", []
    for col, val in (("supplier_id", supplier_id), ("invoice_number", invoice_number),
                     ("po_number", po_number)):
        if val:
            q += f" AND {col}=?"
            args.append(val)
    with db.connect() as c:
        rows = c.execute(q + " ORDER BY invoice_id", args).fetchall()
        return {"invoices": [_invoice_with_lines(c, r) for r in rows]}


@mcp.tool()
def list_invoices(role: str) -> dict[str, Any]:
    """All invoice records (headers only)."""
    require(role, "erp.read")
    with db.connect() as c:
        return {"invoices": _rows(c.execute("SELECT * FROM invoices ORDER BY invoice_id"))}


# ---------------------------------------------------------------------------- write tools
def _check_write(role: str, actor: str, token: str, case_id: str, action: str) -> None:
    require(role, "erp.write")
    if not verify_token(token, case_id, action, actor):
        raise ToolError("REFUSED: missing or invalid human-approval token (a human must approve on the page).")


@mcp.tool()
def create_invoice(role: str, actor: str, approval_token: str, case_id: str,
                   status: str, invoice: dict[str, Any]) -> dict[str, Any]:
    """Create an invoice record. Needs the Manager role and a valid approval token."""
    _check_write(role, actor, approval_token, case_id, f"create_invoice:{status}")
    if status not in VALID_STATUSES:
        raise ToolError(f"Invalid status '{status}'.")
    with db.connect() as c:
        dup = c.execute("SELECT invoice_id FROM invoices WHERE supplier_id=? AND invoice_number=?",
                        (invoice["supplier_id"], invoice["invoice_number"])).fetchone()
        if dup:
            raise ToolError(f"Invoice {invoice['invoice_number']} already exists as {dup[0]}.")
        n = c.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] + 1
        invoice_id = f"ERP-INV-{n:04d}"
        c.execute(
            "INSERT INTO invoices (invoice_id, supplier_id, invoice_number, invoice_date, po_number,"
            " subtotal, tax, total, status, status_reason, case_id, created_by)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (invoice_id, invoice["supplier_id"], invoice["invoice_number"], invoice.get("invoice_date"),
             invoice.get("po_number"), invoice.get("subtotal"), invoice.get("tax"), invoice.get("total"),
             status, invoice.get("status_reason", ""), case_id, actor))
        for i, ln in enumerate(invoice.get("lines", []), start=1):
            c.execute("INSERT INTO invoice_lines VALUES (?,?,?,?,?,?,?)",
                      (invoice_id, i, ln.get("item_code"), ln.get("description"), ln.get("qty"),
                       ln.get("unit_price"), ln.get("line_total")))
    return {"created": True, "invoice_id": invoice_id, "status": status}


@mcp.tool()
def update_invoice_status(role: str, actor: str, approval_token: str, case_id: str,
                          invoice_id: str, status: str, reason: str = "") -> dict[str, Any]:
    """Change an invoice's status. Needs the Manager role and a valid approval token."""
    _check_write(role, actor, approval_token, case_id, f"update_invoice_status:{invoice_id}:{status}")
    if status not in VALID_STATUSES:
        raise ToolError(f"Invalid status '{status}'.")
    with db.connect() as c:
        cur = c.execute("UPDATE invoices SET status=?, status_reason=? WHERE invoice_id=?",
                        (status, reason, invoice_id))
        if cur.rowcount == 0:
            raise ToolError(f"Invoice {invoice_id} not found.")
    return {"updated": True, "invoice_id": invoice_id, "status": status}


if __name__ == "__main__":
    mcp.run("stdio")
