"""Writes one supplier-contract document per supplier into app/rag/docs/.
Prices come from the same seed data as the ERP purchase orders (so they agree)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.erp import seed  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "app" / "rag" / "docs"

PRICES = {
    "SUP-001": [("WID-A", "Widget A", 12.50), ("WID-B", "Widget B", 8.00), ("BOLT-M8", "M8 Bolt Box", 4.20)],
    "SUP-002": [("PAPER-A4", "A4 Paper Ream", 5.00), ("PEN-BLK", "Black Pen Box", 9.90),
                ("STAPLE-26", "Staples 26/6", 2.10), ("FOLDER-A", "Card Folder A4", 1.35),
                ("NOTE-3X3", "Sticky Notes 3x3", 3.60)],
    "SUP-003": [(c, d, p) for c, d, _, p in seed.packaging_items()],
}


def build():
    for sid, name, *_rest, terms in seed.SUPPLIERS:
        days = terms.split()[-1]
        lines = "\n".join(f"- {c} | {d} | USD {p:.2f} per unit" for c, d, p in PRICES[sid])
        text = f"""---
doc_id: CON-{sid}
title: Supply Agreement - {name}
type: contract
supplier_id: {sid}
---

## 1. Parties
This supply agreement is between {seed.COMPANY} (the Buyer) and {name} (the Supplier). It runs from 2026-01-01 to 2027-12-31.

## 2. Payment terms
Payment terms: {terms}. The Buyer pays within {days} days of the invoice date. No early-payment discount applies.

## 3. Agreed prices
The Supplier will invoice at the agreed unit prices listed here. Prices are in USD and exclude tax.
{lines}

## 4. Invoicing
Each invoice must quote the Buyer's purchase order number and list quantities and unit prices per line.
"""
        (OUT / f"CONTRACT-{sid}.md").write_text(text)
        print("wrote", OUT / f"CONTRACT-{sid}.md")


if __name__ == "__main__":
    build()
