"""Read an uploaded invoice (digital PDF, scanned PDF, or photo) into one text block per page."""
import glob
import os
import shutil
from pathlib import Path

import cv2
import numpy as np
import pdfplumber
from pdf2image import convert_from_path
from pdf2image.exceptions import PDFInfoNotInstalledError

from app.extraction.ocr import ocr_image

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
MIN_TEXT_CHARS = 40           # fewer characters than this on a PDF page => it is a scan
SCAN_DPI = 220

POPPLER_HELP = ("Poppler is not installed (or not found), so scanned PDFs cannot be opened. Install it and restart: "
                "Windows: https://github.com/oschwartz10612/poppler-windows/releases (unzip, then add its "
                "'Library\\bin' folder to PATH, or set the POPPLER_PATH environment variable to that folder)  |  "
                "macOS: brew install poppler  |  Linux: sudo apt install poppler-utils.")


def _poppler_path():
    """Folder containing pdftoppm: POPPLER_PATH, or PATH, or the usual Windows unzip locations."""
    env = os.environ.get("POPPLER_PATH")
    if env and os.path.isdir(env):
        return env
    if shutil.which("pdftoppm"):
        return None
    for d in (r"C:\poppler\Library\bin", r"C:\poppler\bin"):
        if os.path.exists(os.path.join(d, "pdftoppm.exe")):
            return d
    home = os.path.expanduser("~")
    for pattern in (r"C:\poppler*\**\bin", r"C:\Program Files\poppler*\**\bin",
                    os.path.join(home, "poppler*", "**", "bin"),
                    os.path.join(home, "Downloads", "poppler*", "**", "bin"),
                    os.path.join(home, "Downloads", "Release*", "**", "bin")):
        for d in glob.glob(pattern, recursive=True):
            if os.path.exists(os.path.join(d, "pdftoppm.exe")):
                return d
    return None


def load_pages(path: Path) -> dict:
    """-> {"kind": "digital_pdf"|"scanned_pdf"|"photo", "pages": [str], "confidence": 0-1,
           "page_sources": ["text-layer"|"ocr"], "n_pages": int}"""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise ValueError("Could not open the image file.")
        text, conf = ocr_image(bgr, photo=True)
        return {"kind": "photo", "pages": [text], "confidence": conf / 100, "page_sources": ["ocr"],
                "n_pages": 1}
    if ext != ".pdf":
        raise ValueError(f"Unsupported file type '{ext}'. Upload a PDF, JPG or PNG.")

    pages, sources, confs = [], [], []
    with pdfplumber.open(path) as pdf:
        n = len(pdf.pages)
        raster = None
        for i, page in enumerate(pdf.pages):
            text = (page.extract_text() or "").strip()
            if len(text) >= MIN_TEXT_CHARS:
                pages.append(text)
                sources.append("text-layer")
                confs.append(1.0)
                continue
            if raster is None:                      # render lazily, only for scanned PDFs
                try:
                    raster = convert_from_path(str(path), dpi=SCAN_DPI, poppler_path=_poppler_path())
                except PDFInfoNotInstalledError:
                    raise RuntimeError(POPPLER_HELP) from None
            bgr = cv2.cvtColor(np.array(raster[i].convert("RGB")), cv2.COLOR_RGB2BGR)
            t, c = ocr_image(bgr, photo=False)
            pages.append(t)
            sources.append("ocr")
            confs.append(c / 100)
    kind = "digital_pdf" if all(s == "text-layer" for s in sources) else "scanned_pdf"
    return {"kind": kind, "pages": pages, "page_sources": sources, "n_pages": n,
            "confidence": sum(confs) / len(confs) if confs else 0.0}
