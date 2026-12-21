"""Tiny RAG layer: chunk the policy + contract documents, index them with TF-IDF, and return
the best-matching chunks together with a citation (document id + section number).

No internet or embedding model is needed, so it works offline. The interface (`search`) is the
only thing the agents use, so TF-IDF can later be swapped for embeddings without touching them.
"""
import re
from dataclasses import dataclass, field
from decimal import Decimal

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

from app import config

MAX_BULLETS_PER_CHUNK = 8
TOKEN = r"[A-Za-z0-9][A-Za-z0-9\-\.]*[A-Za-z0-9]|[A-Za-z0-9]"


@dataclass
class Chunk:
    doc_id: str
    title: str
    doc_type: str
    supplier_id: str
    section: str          # e.g. "3.2"
    heading: str
    text: str
    cite: str = field(init=False)

    def __post_init__(self):
        self.cite = f"{self.doc_id} §{self.section}"

    def as_hit(self, score: float) -> dict:
        return {"cite": self.cite, "doc_id": self.doc_id, "title": self.title, "section": self.section,
                "heading": self.heading, "text": self.text, "supplier_id": self.supplier_id,
                "doc_type": self.doc_type, "score": round(float(score), 3)}


def _parse_doc(path) -> list[Chunk]:
    raw = path.read_text()
    meta, body = {}, raw
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body = m.group(2)
    chunks = []
    for part in re.split(r"(?m)^## ", body):
        part = part.strip()
        if not part:
            continue
        heading, _, text = part.partition("\n")
        num = re.match(r"^(\d+(?:\.\d+)?)\.?\s+(.*)$", heading)
        section, title = (num.group(1), num.group(2)) if num else ("0", heading)
        text = text.strip()
        lines = text.splitlines()
        bullets = [ln for ln in lines if ln.lstrip().startswith("- ")]
        intro = [ln for ln in lines if not ln.lstrip().startswith("- ")]
        groups = [bullets[i:i + MAX_BULLETS_PER_CHUNK] for i in range(0, len(bullets), MAX_BULLETS_PER_CHUNK)] \
            if len(bullets) > MAX_BULLETS_PER_CHUNK else [bullets]
        for g in groups:
            body_text = "\n".join(intro + g).strip()
            chunks.append(Chunk(meta.get("doc_id", path.stem), meta.get("title", path.stem),
                                meta.get("type", ""), meta.get("supplier_id", ""),
                                section, title, f"{title}. {body_text}" if body_text else title))
    return chunks


class KnowledgeBase:
    def __init__(self, docs_dir=None):
        docs_dir = docs_dir or config.DOCS_DIR
        self.chunks: list[Chunk] = []
        for p in sorted(docs_dir.glob("*.md")):
            self.chunks.extend(_parse_doc(p))
        self.vec = TfidfVectorizer(lowercase=True, token_pattern=TOKEN, sublinear_tf=True,
                                   ngram_range=(1, 2))
        self.matrix = self.vec.fit_transform([f"{c.heading} {c.text}" for c in self.chunks])

    def search(self, query: str, k: int = 3, doc_type: str = "", supplier_id: str = "") -> list[dict]:
        scores = linear_kernel(self.vec.transform([query]), self.matrix).ravel()
        ranked = sorted(range(len(self.chunks)), key=lambda i: -scores[i])
        hits = []
        for i in ranked:
            c = self.chunks[i]
            if doc_type and c.doc_type != doc_type:
                continue
            if supplier_id and c.supplier_id != supplier_id:
                continue
            if scores[i] <= 0:
                break
            hits.append(c.as_hit(scores[i]))
            if len(hits) == k:
                break
        return hits


# ---------------------------------------------------------------------------- helpers
def find_price_line(hits: list[dict], item_code: str):
    """From retrieved contract chunks, pull the line for one item -> (price, quote, cite) or None."""
    pat = re.compile(rf"^\s*-\s*{re.escape(item_code)}\s*\|[^|]*\|\s*USD\s*([\d.]+)", re.I | re.M)
    for h in hits:
        m = pat.search(h["text"])
        if m:
            line = next(ln.strip().lstrip("- ").strip() for ln in h["text"].splitlines() if item_code.lower() in ln.lower())
            return Decimal(m.group(1)), line, h["cite"]
    return None


def find_terms(hits: list[dict]):
    """From retrieved contract chunks, pull 'Payment terms: Net N' -> (terms, days, quote, cite)."""
    for h in hits:
        m = re.search(r"Payment terms:\s*(Net\s*(\d+))", h["text"], re.I)
        if m:
            sentence = re.search(r"Payment terms:[^.]*\.", h["text"]).group(0)
            return m.group(1), int(m.group(2)), sentence, h["cite"]
    return None
