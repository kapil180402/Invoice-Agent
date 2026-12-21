"""Turn the text of an invoice (from a PDF text layer or from OCR) into structured data."""
import re
from decimal import Decimal, InvalidOperation

NUM = r"[\d,]+\.\d{2,4}"
LINE_RE = re.compile(
    rf"^(?P<code>\S+)\s+(?P<desc>.+?)\s+(?P<qty>\d+(?:\.\d+)?)\s+\$?(?P<price>{NUM})\s+\$?(?P<total>{NUM})\s*$")
SKIP_WORDS = ("subtotal", "sub total", "total", "tax", "vat", "gst", "page", "balance", "amount due")


def to_dec(s) -> Decimal | None:
    try:
        return Decimal(str(s).replace(",", "").replace("$", "").strip())
    except (InvalidOperation, AttributeError):
        return None


def _fix_po(raw: str) -> str:
    """OCR often confuses O/0 and I/l/1 inside numbers: PO-1OO1 -> PO-1001."""
    digits = re.sub(r"^PO[-\s]?", "", raw.upper())
    digits = digits.translate(str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"}))
    return f"PO-{digits}"


def parse_invoice(pages: list[str]) -> dict:
    text = "\n".join(pages)
    flat = re.sub(r"[ \t]+", " ", text)

    def first(pattern, flags=re.I | re.M, src=flat):
        m = re.search(pattern, src, flags)
        return m.group(1).strip() if m else None

    inv = {
        "invoice_number": first(r"invoice[ \t]*(?:no\b\.?|number|#)[ \t]*[:\-]?[ \t]*([A-Z0-9][A-Z0-9\-/]{2,})"),
        "invoice_date": first(r"invoice\s*date\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})"),
        "po_number": None,
        "payment_terms": first(r"payment\s*terms?\s*[:\-]?\s*(.+)$"),
        "supplier_contact": first(r"contact\s*[:\-]?\s*([A-Za-z][A-Za-z .'\-]+?)(?=\s+tel\b|\s+phone\b|$)"),
        "supplier_phone": first(r"(?:tel|phone)\.?\s*[:\-]?\s*(\+?\d[\d\s\-().]{6,}\d)"),
        "bank_account": first(r"(?:acct|account)(?:\s*(?:no|number))?\.?\s*[:#]?\s*(\d{6,})"),
        "currency": "USD" if re.search(r"\bUSD\b|\$", flat) else None,
    }
    po = re.search(r"\b(?:PO|P\.O\.)[-\s]?([0-9OIlSB]{3,})\b", flat)
    if po:
        inv["po_number"] = _fix_po(po.group(1))
    if inv["invoice_number"]:
        inv["invoice_number"] = inv["invoice_number"].upper()

    # header text = everything before the line-item table starts (used to identify the supplier)
    head = []
    for ln in text.splitlines():
        if re.match(r"(?i)^\s*(item\s*code|code)\b.*(qty|quantity)", ln):
            break
        if ln.strip():
            head.append(ln.strip())
    inv["header_text"] = "\n".join(head[:12])

    # totals
    def money(pattern):
        m = re.search(pattern, text, re.I | re.M)
        return to_dec(m.group(1)) if m else None

    inv["subtotal"] = money(rf"^\s*sub\s*-?\s*total\b[^\d\n]*({NUM})\s*$")
    inv["tax"] = money(rf"^\s*(?:tax|vat|gst)\b[^\n]*?\$?({NUM})\s*$")
    inv["total"] = money(rf"^\s*(?:grand\s+)?total(?:\s+due|\s+amount)?\b[^\d\n]*({NUM})\s*$")

    # line items (with the page each came from)
    lines = []
    for page_no, page in enumerate(pages, start=1):
        for raw in page.splitlines():
            ln = raw.strip()
            if not ln or ln.lower().startswith(SKIP_WORDS):
                continue
            m = LINE_RE.match(ln)
            if not m:
                continue
            qty, price, total = to_dec(m["qty"]), to_dec(m["price"]), to_dec(m["total"])
            if None in (qty, price, total):
                continue
            lines.append({"page": page_no, "item_code": m["code"].upper(), "description": m["desc"].strip(),
                          "qty": qty, "unit_price": price, "line_total": total})
    for i, ln in enumerate(lines, start=1):
        ln["line_no"] = i
    inv["lines"] = lines
    return inv


REQUIRED = ("invoice_number", "invoice_date", "po_number", "total")


def missing_fields(inv: dict) -> list[str]:
    miss = [f for f in REQUIRED if not inv.get(f)]
    if not inv.get("lines"):
        miss.append("line items")
    return miss
