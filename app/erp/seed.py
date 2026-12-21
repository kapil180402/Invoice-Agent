"""Synthetic ERP data (mock system of record). All names, phones and accounts are fictional."""

COMPANY = "Contoso Manufacturing Inc."

SUPPLIERS = [
    # id, name, contact_name, phone, email, bank_account, payment_terms
    ("SUP-001", "Acme Industrial Supplies Ltd", "Jane Whitfield", "+1-555-014-2288",
     "jane.whitfield@acme-industrial.example", "4417123456789", "Net 30"),
    ("SUP-002", "Northwind Office Co", "Marcus Tran", "+1-555-019-7731",
     "marcus.tran@northwind-office.example", "5521987654321", "Net 45"),
    ("SUP-003", "BrightPack Ltd", "Priya Nair", "+1-555-011-4096",
     "priya.nair@brightpack.example", "6630112233445", "Net 60"),
]

# Packaging catalogue for the big (3-page) BrightPack order.
_PKG_NAMES = [
    "Small box", "Medium box", "Large box", "XL box", "Mailer bag S", "Mailer bag M",
    "Mailer bag L", "Packing tape 48mm", "Packing tape 72mm", "Stretch wrap roll",
    "Bubble wrap 10m", "Bubble wrap 50m", "Foam sheet 5mm", "Foam sheet 10mm",
    "Corner protector", "Edge guard", "Label roll 100x150", "Label roll 50x80",
    "Fragile sticker pack", "Void fill paper", "Paper tape", "Pallet wrap",
    "Strapping band", "Strapping buckle", "Invoice wallet", "Silica gel pack",
    "Kraft paper roll", "Tissue paper pack", "Poly bag 200x300", "Poly bag 300x400",
    "Box divider set", "Gift box",
]


def packaging_items():
    """[(code, description, qty, unit_price)] - deterministic so contract + PO + invoice agree."""
    items = []
    for i, name in enumerate(_PKG_NAMES, start=1):
        price = round(1.10 + ((i * 37) % 90) / 10, 2)
        qty = 20 + (i * 13) % 80
        items.append((f"PKG-{i:03d}", name, qty, price))
    return items


# Purchase orders: po_number, supplier_id, date, [(code, description, qty, unit_price)]
PURCHASE_ORDERS = [
    ("PO-1001", "SUP-001", "2026-10-05", [
        ("WID-A", "Widget A", 100, 12.50),
        ("WID-B", "Widget B", 50, 8.00),
    ]),
    ("PO-1002", "SUP-001", "2026-10-12", [
        ("BOLT-M8", "M8 Bolt Box", 100, 4.20),
        ("WID-A", "Widget A", 40, 12.50),
    ]),
    ("PO-1003", "SUP-001", "2026-10-14", [
        ("WID-B", "Widget B", 30, 8.00),
    ]),
    ("PO-2001", "SUP-002", "2026-11-02", [
        ("PAPER-A4", "A4 Paper Ream", 60, 5.00),
        ("PEN-BLK", "Black Pen Box", 20, 9.90),
        ("STAPLE-26", "Staples 26/6", 30, 2.10),
        ("FOLDER-A", "Card Folder A4", 40, 1.35),
        ("NOTE-3X3", "Sticky Notes 3x3", 25, 3.60),
    ]),
    ("PO-2002", "SUP-002", "2026-11-10", [
        ("PAPER-A4", "A4 Paper Ream", 100, 5.00),
    ]),
    ("PO-3001", "SUP-003", "2026-11-15", packaging_items()),
]

# Goods receipts: gr_number, po_number, date, [(code, qty_received)]
def _receipts():
    pkg = packaging_items()
    first, second = pkg[:20], pkg[20:]
    return [
        ("GR-5001", "PO-1001", "2026-10-20", [("WID-A", 100), ("WID-B", 50)]),
        ("GR-5002", "PO-1002", "2026-10-26", [("BOLT-M8", 100), ("WID-A", 40)]),
        ("GR-5003", "PO-1003", "2026-10-28", [("WID-B", 30)]),
        ("GR-5004", "PO-2001", "2026-11-08", [("PAPER-A4", 60), ("PEN-BLK", 20), ("STAPLE-26", 30),
                                              ("FOLDER-A", 40), ("NOTE-3X3", 25)]),
        # PO-2002 ordered 100 reams but only 80 have arrived so far
        ("GR-5005", "PO-2002", "2026-11-16", [("PAPER-A4", 80)]),
        # PO-3001 arrived in two deliveries
        ("GR-5010", "PO-3001", "2026-11-22", [(c, q) for c, _, q, _ in first]),
        ("GR-5011", "PO-3001", "2026-11-25", [(c, q) for c, _, q, _ in second]),
    ]


GOODS_RECEIPTS = _receipts()
