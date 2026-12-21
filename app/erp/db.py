"""The mock ERP database (SQLite). Only the ERP MCP server imports this module."""
import sqlite3
from contextlib import contextmanager

from app import config
from app.erp import seed

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
  supplier_id TEXT PRIMARY KEY, name TEXT, contact_name TEXT, phone TEXT, email TEXT,
  bank_account TEXT, payment_terms TEXT);
CREATE TABLE IF NOT EXISTS purchase_orders (
  po_number TEXT PRIMARY KEY, supplier_id TEXT, po_date TEXT, currency TEXT DEFAULT 'USD');
CREATE TABLE IF NOT EXISTS po_lines (
  po_number TEXT, line_no INTEGER, item_code TEXT, description TEXT, qty REAL, unit_price REAL);
CREATE TABLE IF NOT EXISTS goods_receipts (
  gr_number TEXT PRIMARY KEY, po_number TEXT, gr_date TEXT);
CREATE TABLE IF NOT EXISTS gr_lines (
  gr_number TEXT, item_code TEXT, qty_received REAL);
CREATE TABLE IF NOT EXISTS invoices (
  invoice_id TEXT PRIMARY KEY, supplier_id TEXT, invoice_number TEXT, invoice_date TEXT,
  po_number TEXT, subtotal REAL, tax REAL, total REAL, status TEXT, status_reason TEXT,
  case_id TEXT, created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS invoice_lines (
  invoice_id TEXT, line_no INTEGER, item_code TEXT, description TEXT, qty REAL,
  unit_price REAL, line_total REAL);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(config.ERP_DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init(force: bool = False) -> None:
    """Create tables and load the synthetic data (only if the DB is empty, or if force)."""
    if force and config.ERP_DB.exists():
        config.ERP_DB.unlink()
    with connect() as c:
        c.executescript(SCHEMA)
        if c.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0]:
            return
        c.executemany("INSERT INTO suppliers VALUES (?,?,?,?,?,?,?)", seed.SUPPLIERS)
        for po_number, supplier_id, po_date, lines in seed.PURCHASE_ORDERS:
            c.execute("INSERT INTO purchase_orders (po_number, supplier_id, po_date) VALUES (?,?,?)",
                      (po_number, supplier_id, po_date))
            for n, (code, desc, qty, price) in enumerate(lines, start=1):
                c.execute("INSERT INTO po_lines VALUES (?,?,?,?,?,?)",
                          (po_number, n, code, desc, qty, price))
        for gr_number, po_number, gr_date, lines in seed.GOODS_RECEIPTS:
            c.execute("INSERT INTO goods_receipts VALUES (?,?,?)", (gr_number, po_number, gr_date))
            c.executemany("INSERT INTO gr_lines VALUES (?,?,?)",
                          [(gr_number, code, qty) for code, qty in lines])
