"""Get positioned words out of PDFs (text layer or OCR) and images."""
from __future__ import annotations

import logging
from pathlib import Path

from .models import Document, Line, Page, Word
from .textutil import normalize

log = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
MIN_CHARS_FOR_TEXT_PAGE = 25
OCR_DPI = 300


class PasswordRequired(Exception):
    pass


def load_document(path: str | Path, password: str | None = None, ocr: str = "auto",
                  ocr_engine: str = "tesseract") -> Document:
    """Return every page's words.

    ocr: "auto" (OCR only pages without a text layer), "off", or "force".
    """
    path = Path(path)
    if path.suffix.lower() in IMAGE_SUFFIXES:
        from PIL import Image

        img = Image.open(path)
        img.load()
        words = ocr_image(img, scale=1.0, engine=ocr_engine)
        return Document(str(path), [Page(0, img.width, img.height, words, "ocr")])

    try:
        return _load_with_pdfplumber(path, password, ocr, ocr_engine)
    except PasswordRequired:
        raise
    except Exception as exc:  # malformed PDFs: pdfium rebuilds broken xref tables
        if _is_password_error(exc):
            raise PasswordRequired(str(path)) from exc
        log.warning("pdfplumber failed (%s); falling back to pypdfium2", exc)
        try:
            return _load_with_pdfium(path, password, ocr, ocr_engine)
        except Exception as exc2:
            if _is_password_error(exc2):
                raise PasswordRequired(str(path)) from exc2
            raise


def _is_password_error(exc: BaseException | None) -> bool:
    seen = 0
    while exc is not None and seen < 6:
        name = type(exc).__name__.lower()
        msg = " ".join(str(a) for a in getattr(exc, "args", ())).lower() + str(exc).lower()
        if "password" in name or "password" in msg or "encrypt" in msg:
            return True
        exc = exc.__cause__ or exc.__context__ or next((a for a in getattr(exc, "args", ())
                                                       if isinstance(a, BaseException)), None)
        seen += 1
    return False


def _load_with_pdfplumber(path: Path, password, ocr, ocr_engine) -> Document:
    import pdfplumber

    try:
        pdf = pdfplumber.open(str(path), password=password or "")
    except Exception as exc:
        if _is_password_error(exc):
            raise PasswordRequired(str(path)) from exc
        raise
    pages: list[Page] = []
    with pdf:
        for i, p in enumerate(pdf.pages):
            n_chars = len(p.chars)
            if ocr == "force" or (ocr == "auto" and n_chars < MIN_CHARS_FOR_TEXT_PAGE):
                if ocr == "off":
                    pages.append(Page(i, p.width, p.height, [], "text"))
                    continue
                words = _ocr_pdf_page(path, i, password, ocr_engine)
                pages.append(Page(i, p.width, p.height, words, "ocr"))
                continue
            raw = p.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False,
                                  use_text_flow=False)
            words = [Word(normalize(w["text"]), w["x0"], w["x1"], w["top"], w["bottom"]) for w in raw]
            pages.append(Page(i, p.width, p.height, words, "text"))
    return Document(str(path), pages)


def _load_with_pdfium(path: Path, password, ocr, ocr_engine) -> Document:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path), password=password)
    pages: list[Page] = []
    for i in range(len(pdf)):
        page = pdf[i]
        w, h = page.get_size()
        tp = page.get_textpage()
        words = _pdfium_words(tp, h)
        if ocr == "force" or (ocr == "auto" and sum(len(x.text) for x in words) < MIN_CHARS_FOR_TEXT_PAGE):
            words = ocr_image(page.render(scale=OCR_DPI / 72).to_pil(), OCR_DPI / 72, ocr_engine)
            pages.append(Page(i, w, h, words, "ocr"))
        else:
            pages.append(Page(i, w, h, words, "text"))
    return Document(str(path), pages)


def _pdfium_words(tp, page_height: float) -> list[Word]:
    """Rebuild words from pdfium character boxes (top-left origin, like pdfplumber)."""
    words: list[Word] = []
    cur, box = [], None
    n = tp.count_chars()
    for idx in range(n):
        ch = tp.get_text_range(idx, 1)
        if not ch or ch.isspace():
            if cur:
                words.append(Word(normalize("".join(cur)), *box))
                cur, box = [], None
            continue
        l, b, r, t = tp.get_charbox(idx)
        top, bottom = page_height - t, page_height - b
        if cur and box and (l - box[1] > 2.5 or abs(top - box[2]) > 3):
            words.append(Word(normalize("".join(cur)), *box))
            cur, box = [], None
        cur.append(ch)
        box = [l, r, top, bottom] if box is None else [box[0], r, min(box[2], top), max(box[3], bottom)]
    if cur:
        words.append(Word(normalize("".join(cur)), *box))
    return words


def _ocr_pdf_page(path: Path, index: int, password, engine) -> list[Word]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path), password=password)
    scale = OCR_DPI / 72
    img = pdf[index].render(scale=scale).to_pil()
    return ocr_image(img, scale, engine)


# ---------------------------------------------------------------- OCR

def _preprocess(img):
    from PIL import ImageOps

    g = ImageOps.grayscale(img)
    g = ImageOps.autocontrast(g)
    return g


def ocr_image(img, scale: float, engine: str = "tesseract") -> list[Word]:
    """OCR an image; coordinates are divided by ``scale`` to match PDF points."""
    img = _preprocess(img)
    if engine == "rapidocr":
        return _ocr_rapid(img, scale)
    return _ocr_tesseract(img, scale)


def _ocr_tesseract(img, scale: float) -> list[Word]:
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("OCR needs pytesseract and the Tesseract binary with 'por' data "
                           "(pip install pytesseract; apt/brew install tesseract tesseract-lang)") from exc
    langs = "por"
    try:
        if "por" not in pytesseract.get_languages(config=""):
            log.warning("Tesseract 'por' language data not found; using 'eng'")
            langs = "eng"
    except Exception:  # pragma: no cover
        pass
    data = pytesseract.image_to_data(img, lang=langs, config="--psm 6 -c preserve_interword_spaces=1",
                                     output_type=pytesseract.Output.DICT)
    words = []
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        if not text:
            continue
        try:
            if float(data["conf"][i]) < 0:
                continue
        except (TypeError, ValueError):
            pass
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(Word(normalize(fix_ocr_token(text)), x / scale, (x + w) / scale, y / scale, (y + h) / scale))
    return words


def _ocr_rapid(img, scale: float) -> list[Word]:
    try:
        from rapidocr import RapidOCR
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("pip install rapidocr onnxruntime to use --ocr-engine rapidocr") from exc
    import numpy as np

    engine = RapidOCR()
    res = engine(np.array(img.convert("RGB")))
    words: list[Word] = []
    boxes = getattr(res, "boxes", None)
    txts = getattr(res, "txts", None)
    if boxes is None or txts is None:
        return words
    for box, txt in zip(boxes, txts):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1, top, bottom = min(xs), max(xs), min(ys), max(ys)
        # RapidOCR returns text runs; split into words with proportional x positions
        parts = txt.split()
        total = max(sum(len(p) for p in parts) + len(parts) - 1, 1)
        cx = x0
        for p in parts:
            w = (x1 - x0) * len(p) / total
            words.append(Word(normalize(fix_ocr_token(p)), cx / scale, (cx + w) / scale, top / scale, bottom / scale))
            cx += w + (x1 - x0) / total
    return words


_OCR_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "S": "5", "B": "8"})


def fix_ocr_token(tok: str) -> str:
    """Fix letter/digit confusions only inside tokens that look numeric (amounts, dates)."""
    import re

    core = tok.strip("R$()+-*")
    if len(core) >= 3 and re.fullmatch(r"[\dOolI|SB.,/]+", core) and re.search(r"\d", core) \
            and re.search(r"[.,/]", core):
        return tok.replace(core, core.translate(_OCR_DIGIT_FIX))
    return tok


# ---------------------------------------------------------------- lines

def group_lines(words: list[Word], page: int = 0, tol: float = 3.0) -> list[Line]:
    """Cluster words into visual lines by vertical position, then sort left to right."""
    if not words:
        return []
    ws = sorted(words, key=lambda w: (round(w.top, 1), w.x0))
    lines: list[list[Word]] = []
    cur_mid = None
    for w in ws:
        mid = (w.top + w.bottom) / 2
        if lines and cur_mid is not None and abs(mid - cur_mid) <= tol:
            lines[-1].append(w)
            n = len(lines[-1])
            cur_mid = cur_mid + (mid - cur_mid) / n
        else:
            lines.append([w])
            cur_mid = mid
    return [Line(sorted(l, key=lambda w: w.x0), page) for l in lines]


def document_lines(doc: Document, split_columns: bool = False) -> list[Line]:
    """All lines of a document in reading order; optionally read each page as two columns."""
    out: list[Line] = []
    for p in doc.pages:
        if split_columns and p.words:
            mid = p.width / 2
            left = [w for w in p.words if w.xc < mid]
            right = [w for w in p.words if w.xc >= mid]
            for col, ws in enumerate((left, right)):
                for ln in group_lines(ws, p.number):
                    ln.block = p.number * 2 + col
                    out.append(ln)
        else:
            for ln in group_lines(p.words, p.number):
                ln.block = p.number * 2
                out.append(ln)
    return out
