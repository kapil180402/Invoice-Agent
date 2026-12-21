"""Audit log + personal-data masking.

Every agent step, tool call, retrieval, approval (and refusal) is written here. Before anything
is stored it passes through `Masker`, so names, phone numbers, e-mails and account numbers never
reach the log in clear text. Masking works three ways:
  1. by field name  (contact_name, phone, bank_account, licence_number ...)
  2. by pattern     (phone numbers, e-mails, long digit runs such as account numbers)
  3. by value       (anything we have *seen* in a tool result under a PII field is remembered
                     and replaced wherever else it appears)
"""
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app import config

NAME_KEYS = {"contact_name", "contact", "supplier_contact", "name_person", "person", "approver_name",
             "customer_name", "driver_name"}
ID_KEYS = {"phone", "supplier_phone", "tel", "telephone", "mobile", "email", "bank_account", "account_number",
           "account", "iban", "licence_number", "license_number", "driver_licence", "sort_code"}

PHONE_RE = re.compile(r"\+\d[\d\-\s().]{7,}\d|\(?\d{3}\)?[-\s.]\d{3}[-\s.]\d{4}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LONGNUM_RE = re.compile(r"(?<![A-Za-z0-9])\d{8,}(?![A-Za-z0-9])")


def mask_id(value: str) -> str:
    v = str(value)
    if "@" in v:
        user, _, dom = v.partition("@")
        return f"{user[:1]}***@{dom}"
    digits = re.sub(r"\D", "", v)
    keep = digits[-2:] if len(digits) >= 2 else ""
    return f"***{keep}" if digits else "***"


def mask_name(value: str) -> str:
    return " ".join(w[:1] + "***" for w in str(value).split())


class Masker:
    def __init__(self):
        self._known: dict[str, str] = {}   # raw value -> masked value
        self._lock = threading.Lock()

    def register(self, value, kind="id"):
        value = str(value or "").strip()
        if len(value) < 4:
            return
        with self._lock:
            self._known[value] = mask_name(value) if kind == "name" else mask_id(value)

    def learn(self, obj):
        """Remember PII values found under PII keys anywhere inside `obj`."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                lk = str(k).lower()
                if isinstance(v, (str, int)) and lk in NAME_KEYS:
                    self.register(v, "name")
                elif isinstance(v, (str, int)) and lk in ID_KEYS:
                    self.register(v, "id")
                else:
                    self.learn(v)
        elif isinstance(obj, list):
            for v in obj:
                self.learn(v)

    def text(self, s: str) -> str:
        with self._lock:
            known = sorted(self._known.items(), key=lambda kv: -len(kv[0]))
        for raw, masked in known:
            s = s.replace(raw, masked)
        s = EMAIL_RE.sub(lambda m: mask_id(m.group(0)), s)
        s = PHONE_RE.sub(lambda m: mask_id(m.group(0)), s)
        s = LONGNUM_RE.sub(lambda m: mask_id(m.group(0)), s)
        return s

    def mask(self, obj):
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                lk = str(k).lower()
                if lk in NAME_KEYS and v not in (None, ""):
                    out[k] = mask_name(v)
                elif lk in ID_KEYS and v not in (None, ""):
                    out[k] = mask_id(v)
                else:
                    out[k] = self.mask(v)
            return out
        if isinstance(obj, list):
            return [self.mask(v) for v in obj]
        if isinstance(obj, str):
            return self.text(obj)
        return obj


masker = Masker()

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, case_id TEXT, role TEXT, actor TEXT,
  kind TEXT, agent TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY, created_at TEXT, filename TEXT, fingerprint TEXT, role TEXT, actor TEXT,
  supplier_id TEXT, invoice_number TEXT, verdict TEXT, status TEXT, data TEXT);
"""


@contextmanager
def app_db():
    conn = sqlite3.connect(config.APP_DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def write(case_id, role, actor, kind, agent, action, detail=None):
    """kind: system | supervisor | agent | tool_call | retrieval | approval | denied"""
    detail = masker.mask(detail if detail is not None else {})
    row = (datetime.now(timezone.utc).isoformat(timespec="milliseconds"), case_id or "", role or "",
           actor or "", kind, agent or "", masker.text(str(action)),
           json.dumps(detail, default=str))
    with app_db() as c:
        c.execute("INSERT INTO audit (ts, case_id, role, actor, kind, agent, action, detail)"
                  " VALUES (?,?,?,?,?,?,?,?)", row)


def read(case_id: str = "", limit: int = 1000) -> list[dict]:
    with app_db() as c:
        if case_id:
            rows = c.execute("SELECT * FROM audit WHERE case_id=? ORDER BY id LIMIT ?",
                             (case_id, limit)).fetchall()
        else:
            rows = c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            rows = rows[::-1]
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = json.loads(d["detail"] or "{}")
        out.append(d)
    return out
