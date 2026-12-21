"""Intake agent: reads the uploaded invoice (digital PDF / scan / photo) and extracts the data."""
import hashlib
from pathlib import Path

from app.extraction import llm_fallback
from app.extraction.loader import load_pages
from app.extraction.parser import missing_fields, parse_invoice

NAME = "Intake agent"
LOW_CONFIDENCE = 0.60


class IntakeAgent:
    name = NAME

    def run(self, ctx, path: Path) -> dict:
        path = Path(path)
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        ctx.step(NAME, f"Reading '{path.name}'")

        loaded = load_pages(path)
        pages = loaded["pages"]
        inv = parse_invoice(pages)
        miss = missing_fields(inv)
        used_llm = False

        # Optional: a vision model can re-read a poor photo (only if an API key is configured)
        if (miss or loaded["confidence"] < LOW_CONFIDENCE) and loaded["kind"] == "photo" \
                and llm_fallback.available():
            text = llm_fallback.transcribe_image(path)
            if text:
                inv2 = parse_invoice([text])
                if len(missing_fields(inv2)) < len(miss):
                    inv, miss, used_llm = inv2, missing_fields(inv2), True

        sources = sorted(set(loaded["page_sources"]))
        how = {"digital_pdf": "digital PDF (text layer read directly)",
               "scanned_pdf": "scanned PDF (OCR on each page)",
               "photo": "photo (perspective corrected, then OCR)"}[loaded["kind"]]
        ext = {
            "file_kind": loaded["kind"], "read_method": how, "n_pages": loaded["n_pages"],
            "ocr_confidence": round(loaded["confidence"], 3), "page_sources": sources,
            "used_vision_model": used_llm, "fingerprint": fingerprint, "missing_fields": miss,
            **inv,
        }
        ctx.step(NAME, f"Extracted from {how}: {len(inv['lines'])} line item(s) over "
                       f"{loaded['n_pages']} page(s); invoice {inv['invoice_number'] or '?'}, "
                       f"PO {inv['po_number'] or '?'}, total {inv['total'] if inv['total'] is not None else '?'}"
                       + (f". MISSING: {', '.join(miss)}" if miss else ""),
                 {"file_kind": loaded["kind"], "ocr_confidence": round(loaded["confidence"], 3),
                  "fields": {k: v for k, v in inv.items() if k not in ("lines", "header_text")},
                  "n_lines": len(inv["lines"]), "fingerprint": fingerprint[:16]})
        return ext
