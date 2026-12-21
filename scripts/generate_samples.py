"""Creates the sample invoices in /samples (digital PDFs, a scanned 3-page PDF, a phone photo).
Run:  python scripts/generate_samples.py
"""
import io
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import cv2
import numpy as np
from pdf2image import convert_from_bytes
from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.erp import seed  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "samples"
OUT.mkdir(exist_ok=True)
SUP = {s[0]: s for s in seed.SUPPLIERS}
ADDR = {"SUP-001": "12 Foundry Road, Springfield", "SUP-002": "88 Market Street, Riverton",
        "SUP-003": "5 Dockside Way, Portford"}
D = Decimal


def q2(x):
    return D(x).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def render_pdf(spec, rows_per_page) -> bytes:
    """spec: supplier_id, number, date, po, terms, lines[(code,desc,qty,price[,printed_total])],
    optional total_override"""
    sid = spec["supplier_id"]
    _, name, contact, phone, _e, bank, _t = SUP[sid]
    lines = spec["lines"]
    totals = [q2(D(str(l[2])) * D(str(l[3]))) if len(l) < 5 else D(str(l[4])) for l in lines]
    subtotal = sum(totals, D("0"))
    tax = q2(subtotal * D("0.10"))
    total = spec.get("total_override") or (subtotal + tax)

    # split lines over pages
    pages, i = [], 0
    for n in rows_per_page:
        pages.append(range(i, min(i + n, len(lines))))
        i += n
    while i < len(lines):
        pages.append(range(i, min(i + rows_per_page[-1], len(lines))))
        i += rows_per_page[-1]

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    cols = {"code": 50, "desc": 140, "qty": 340, "price": 400, "total": 490}
    for p, idx in enumerate(pages, start=1):
        y = 750
        c.setFont("Helvetica-Bold", 20); c.drawString(50, y, "INVOICE"); y -= 24
        c.setFont("Helvetica-Bold", 12); c.drawString(50, y, name); y -= 15
        c.setFont("Helvetica", 10)
        c.drawString(50, y, ADDR[sid]); y -= 14
        if p == 1:
            c.drawString(50, y, f"Contact: {contact}   Tel: {phone}"); y -= 14
        c.drawString(50, y, f"Invoice No: {spec['number']}"); y -= 14
        c.drawString(50, y, f"Invoice Date: {spec['date']}"); y -= 14
        c.drawString(50, y, f"PO Number: {spec['po']}"); y -= 14
        c.drawString(50, y, f"Payment Terms: {spec['terms']}"); y -= 14
        c.drawString(50, y, f"Bill To: {seed.COMPANY}"); y -= 26
        c.setFont("Helvetica-Bold", 10)
        for key, label in (("code", "Item Code"), ("desc", "Description"), ("qty", "Qty"),
                           ("price", "Unit Price"), ("total", "Line Total")):
            c.drawString(cols[key], y, label)
        c.line(50, y - 4, 560, y - 4); y -= 20
        c.setFont("Helvetica", 10)
        for k in idx:
            code, desc, qty, price = lines[k][:4]
            c.drawString(cols["code"], y, code); c.drawString(cols["desc"], y, desc)
            c.drawString(cols["qty"], y, f"{qty}"); c.drawString(cols["price"], y, f"{D(str(price)):.2f}")
            c.drawString(cols["total"], y, f"{totals[k]:,.2f}"); y -= 18
        y -= 10
        if p == len(pages):
            c.line(350, y + 8, 560, y + 8)
            c.drawString(350, y - 6, "Subtotal"); c.drawString(490, y - 6, f"{subtotal:,.2f}")
            c.drawString(350, y - 22, "Tax (10%)"); c.drawString(490, y - 22, f"{tax:,.2f}")
            c.setFont("Helvetica-Bold", 11)
            c.drawString(350, y - 40, "Total Due"); c.drawString(490, y - 40, f"{total:,.2f}")
            c.setFont("Helvetica", 9)
            c.drawString(50, 90, f"Remit to: Bank Acct {bank}")
        else:
            c.drawString(50, y, "Continued on next page")
        c.setFont("Helvetica", 9); c.drawString(280, 50, f"Page {p} of {len(pages)}")
        c.showPage()
    c.save()
    return buf.getvalue()


def to_images(pdf_bytes, dpi):
    return [np.array(im.convert("L")) for im in convert_from_bytes(pdf_bytes, dpi=dpi)]


def scanify(gray, seed_=1):
    rng = np.random.default_rng(seed_)
    h, w = gray.shape
    angle = rng.uniform(-1.2, 1.2)
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    img = cv2.warpAffine(gray, m, (w, h), borderValue=245, flags=cv2.INTER_LINEAR)
    img = cv2.GaussianBlur(img, (0, 0), 0.7)
    img = np.clip(img.astype(np.float32) * 0.93 + 6 + rng.normal(0, 7, img.shape), 0, 255)
    grad = np.linspace(0.96, 1.0, w)[None, :]
    return (img * grad).astype(np.uint8)


def photoify(gray, seed_=3):
    """Simulate a phone photo: paper on a dark desk, perspective, uneven light, blur, noise."""
    rng = np.random.default_rng(seed_)
    h, w = gray.shape
    bg_h, bg_w = int(h * 1.25), int(w * 1.25)
    canvas_ = (rng.normal(70, 12, (bg_h, bg_w))).clip(0, 255).astype(np.uint8)
    canvas_ = cv2.GaussianBlur(canvas_, (0, 0), 6)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    ox, oy = (bg_w - w) / 2, (bg_h - h) / 2
    dst = np.float32([[ox + 40, oy + 25], [ox + w - 25, oy + 5], [ox + w - 5, oy + h - 30],
                      [ox + 20, oy + h - 5]])
    warped = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(src, dst), (bg_w, bg_h),
                                 borderValue=0)
    mask = cv2.warpPerspective(np.full_like(gray, 255), cv2.getPerspectiveTransform(src, dst),
                               (bg_w, bg_h), borderValue=0) > 0
    img = np.where(mask, warped, canvas_).astype(np.float32)
    yy, xx = np.mgrid[0:bg_h, 0:bg_w]
    light = 0.78 + 0.22 * (xx / bg_w) * 0.6 + 0.22 * (1 - yy / bg_h) * 0.4   # uneven light
    img = cv2.GaussianBlur(img * light, (0, 0), 0.9) + rng.normal(0, 4, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def pdf_from_gray(pages, path, dpi):
    ims = [Image.fromarray(p) for p in pages]
    ims[0].save(path, save_all=True, append_images=ims[1:], resolution=dpi)


def main():
    acme = dict(supplier_id="SUP-001", terms="Net 30")
    nw = dict(supplier_id="SUP-002", terms="Net 45")
    specs = {
        "01_clean_digital_match.pdf": (dict(**acme, number="INV-A-10045", date="2026-10-25", po="PO-1001",
                                            lines=[("WID-A", "Widget A", 100, "12.50"),
                                                   ("WID-B", "Widget B", 50, "8.00")]), [14]),
        "02_price_5pct_over.pdf": (dict(**acme, number="INV-A-10052", date="2026-11-02", po="PO-1002",
                                        lines=[("BOLT-M8", "M8 Bolt Box", 100, "4.41"),
                                               ("WID-A", "Widget A", 40, "12.50")]), [14]),
        "03_duplicate_of_01.pdf": (dict(**acme, number="INV-A-10045", date="2026-10-25", po="PO-1001",
                                        lines=[("WID-A", "Widget A", 100, "12.50"),
                                               ("WID-B", "Widget B", 50, "8.00")]), [14]),
        "06_quantity_over_received.pdf": (dict(**nw, number="INV-NW-3310", date="2026-11-20", po="PO-2002",
                                               lines=[("PAPER-A4", "A4 Paper Ream", 100, "5.00")]), [14]),
        # line total printed as 250.00 instead of 30 x 8.00 = 240.00
        "07_math_error.pdf": (dict(**acme, number="INV-A-10061", date="2026-11-05", po="PO-1003",
                                   lines=[("WID-B", "Widget B", 30, "8.00", "250.00")]), [14]),
        "08_unknown_po.pdf": (dict(**acme, number="INV-A-10070", date="2026-11-06", po="PO-9999",
                                   lines=[("WID-A", "Widget A", 10, "12.50")]), [14]),
    }
    for fname, (spec, rows) in specs.items():
        (OUT / fname).write_bytes(render_pdf(spec, rows))
        print("wrote", fname)

    # scanned 3-page invoice: BrightPack, 32 lines, exactly as ordered/received
    bp = dict(supplier_id="SUP-003", terms="Net 60", number="INV-BP-7781", date="2026-11-28", po="PO-3001",
              lines=[(c, d, q, f"{p:.2f}") for c, d, q, p in seed.packaging_items()])
    pdf = render_pdf(bp, [10, 12, 12])
    pages = [scanify(p, i) for i, p in enumerate(to_images(pdf, 200), start=1)]
    pdf_from_gray(pages, OUT / "04_scanned_3page.pdf", 200)
    print("wrote 04_scanned_3page.pdf", len(pages), "pages")

    # phone photo: Northwind, 5 lines, prints Net 30 although the contract says Net 45
    nw_photo = dict(supplier_id="SUP-002", terms="Net 30", number="INV-NW-3302", date="2026-11-12",
                    po="PO-2001", lines=[("PAPER-A4", "A4 Paper Ream", 60, "5.00"),
                                         ("PEN-BLK", "Black Pen Box", 20, "9.90"),
                                         ("STAPLE-26", "Staples 26/6", 30, "2.10"),
                                         ("FOLDER-A", "Card Folder A4", 40, "1.35"),
                                         ("NOTE-3X3", "Sticky Notes 3x3", 25, "3.60")])
    page = to_images(render_pdf(nw_photo, [14]), 200)[0]
    photo = photoify(page)
    Image.fromarray(photo).convert("RGB").save(OUT / "05_photo_invoice.jpg", quality=72)
    print("wrote 05_photo_invoice.jpg")


if __name__ == "__main__":
    main()
