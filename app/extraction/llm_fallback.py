"""OPTIONAL vision-model fallback for badly photographed invoices.

Off by default. It is only used when ALL of these are true:
  * ANTHROPIC_API_KEY is set,
  * the local OCR result is poor (low confidence or required fields missing).
The model is asked to transcribe the page text; the same parser then runs on it, so every number
still goes through the normal checks. Any error returns None and the app carries on without it.

NOTE: this path needs internet + an API key and was not exercised in the offline build/test
environment; the OCR path (which needs neither) is what the tests cover.
"""
import base64
import os
from pathlib import Path

import requests

MODEL = os.environ.get("AP_VISION_MODEL", "claude-sonnet-5-5")


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def transcribe_image(path: Path) -> str | None:
    if not available():
        return None
    try:
        media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
            Path(path).suffix.lower())
        if not media:
            return None
        data = base64.b64encode(Path(path).read_bytes()).decode()
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": MODEL, "max_tokens": 4000, "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}},
                {"type": "text", "text": "Transcribe this invoice exactly as plain text, one table row "
                                         "per line, keeping all numbers. Do not add commentary."}]}]},
            timeout=90)
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    except Exception:
        return None
