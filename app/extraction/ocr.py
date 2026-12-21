"""Image clean-up + OCR for scanned and photographed invoices (Tesseract, runs locally)."""
import os
import shutil

import cv2
import numpy as np
import pytesseract

# Where tesseract.exe lives on this computer (first one that exists is used).
_TESSERACT_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
    "/opt/homebrew/bin/tesseract",
    "/usr/local/bin/tesseract",
)
_env = os.environ.get("TESSERACT_CMD")
if _env and os.path.exists(_env):
    pytesseract.pytesseract.tesseract_cmd = _env
elif not shutil.which("tesseract"):
    for _p in _TESSERACT_CANDIDATES:
        if os.path.exists(_p):
            pytesseract.pytesseract.tesseract_cmd = _p
            break
TARGET_WIDTH = 2000          # upscale small images so the text is big enough for OCR


def _order_points(pts):
    pts = pts.reshape(4, 2).astype("float32")
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
                    dtype="float32")


def rectify_photo(bgr):
    """Photo of a sheet on a table: find the paper's 4 corners and flatten it. Falls back to the
    original image if no clear sheet is found."""
    h, w = bgr.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (9, 9), 0)
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return bgr
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.25 * h * w:
        return bgr
    approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
    if len(approx) != 4:
        return bgr
    rect = _order_points(approx)
    tl, tr, br, bl = rect
    out_w = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    out_h = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    if out_w < 300 or out_h < 300:
        return bgr
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
    return cv2.warpPerspective(bgr, cv2.getPerspectiveTransform(rect, dst), (out_w, out_h))


def _deskew(gray, max_angle=6.0):
    """Find the small rotation that makes text lines most horizontal (projection profile)."""
    small = cv2.resize(gray, None, fx=800 / gray.shape[1], fy=800 / gray.shape[1])
    bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    best_angle, best_score = 0.0, -1.0
    for angle in np.arange(-max_angle, max_angle + 0.01, 0.25):
        m = cv2.getRotationMatrix2D((bw.shape[1] / 2, bw.shape[0] / 2), angle, 1)
        rot = cv2.warpAffine(bw, m, (bw.shape[1], bw.shape[0]), flags=cv2.INTER_NEAREST)
        score = np.var(rot.sum(axis=1))
        if score > best_score:
            best_angle, best_score = angle, score
    if abs(best_angle) < 0.2:
        return gray
    m = cv2.getRotationMatrix2D((gray.shape[1] / 2, gray.shape[0] / 2), best_angle, 1)
    return cv2.warpAffine(gray, m, (gray.shape[1], gray.shape[0]), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=255)


def preprocess(bgr, photo: bool = False):
    if photo:
        bgr = rectify_photo(bgr)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if gray.shape[1] < TARGET_WIDTH:
        scale = TARGET_WIDTH / gray.shape[1]
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # flatten uneven lighting (shadows on photos): divide by a heavily blurred copy of the image
    bg = cv2.GaussianBlur(gray, (0, 0), 35)
    gray = cv2.divide(gray, bg, scale=255)
    gray = _deskew(gray)
    return gray


def ocr_image(bgr, photo: bool = False):
    """-> (text, mean_confidence 0-100). Text is rebuilt line by line."""
    img = preprocess(bgr, photo=photo)
    d = pytesseract.image_to_data(img, lang="eng", config="--oem 1 --psm 6",
                                  output_type=pytesseract.Output.DICT)
    lines: dict[tuple, list] = {}
    confs = []
    for i, word in enumerate(d["text"]):
        word = word.strip()
        if not word or float(d["conf"][i]) < 0:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        lines.setdefault(key, []).append((d["left"][i], d["top"][i], word))
        confs.append(float(d["conf"][i]))
    rows = []
    for words in lines.values():
        words.sort()
        rows.append((sum(t for _, t, _ in words) / len(words), " ".join(w for _, _, w in words)))
    rows.sort()
    text = "\n".join(t for _, t in rows)
    return text, (sum(confs) / len(confs) if confs else 0.0)
