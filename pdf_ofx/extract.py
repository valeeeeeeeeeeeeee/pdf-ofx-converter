"""Get positioned words out of PDFs (text layer or OCR) and images."""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

from .models import Document, Line, Page, Word
from .textutil import normalize

log = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
MIN_CHARS_FOR_TEXT_PAGE = 25
OCR_DPI = 300
UPSCALE_WIDTH = 1800  # px; low-resolution scans are upscaled to about this width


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

        with Image.open(path) as opened:  # close the file now: Windows can't delete open files
            img = opened.copy()
            img.info = dict(opened.info)
        dpi = (img.info.get("dpi") or (200, 200))[0] or 200
        sc = float(dpi) / 72
        words = ocr_image(img, scale=sc, engine=ocr_engine)
        return Document(str(path), [Page(0, img.width / sc, img.height / sc, words, "ocr")])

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
        # from memory: no file handle left behind if parsing fails halfway (Windows file locks)
        pdf = pdfplumber.open(io.BytesIO(path.read_bytes()), password=password or "")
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

    # read the bytes ourselves so pdfium never holds a handle on the file (Windows can't delete it then)
    pdf = pdfium.PdfDocument(path.read_bytes(), password=password)
    pages: list[Page] = []
    try:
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
    finally:
        pdf.close()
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

    pdf = pdfium.PdfDocument(path.read_bytes(), password=password)
    scale = OCR_DPI / 72
    try:
        img = pdf[index].render(scale=scale).to_pil()
    finally:
        pdf.close()  # before OCR: an OCR error must not leave the PDF open
    return ocr_image(img, scale, engine)


# ---------------------------------------------------------------- OCR

def _preprocess(img):
    from PIL import ImageOps

    g = ImageOps.grayscale(img)
    g = ImageOps.autocontrast(g)
    angle = estimate_skew(g)
    if abs(angle) >= 0.1:
        g = g.rotate(angle, resample=3, expand=True, fillcolor=255)
    if g.width < UPSCALE_WIDTH:  # low-resolution scans/photos: upscale so Tesseract sees ~300 DPI text
        f = UPSCALE_WIDTH / g.width
        g = g.resize((int(g.width * f), int(g.height * f)), resample=3)
    return g


def estimate_skew(gray, max_angle: float = 5.0, step: float = 0.2) -> float:
    """Angle (degrees) that makes text lines horizontal, by maximizing the variance of row sums.

    Returns 0 when numpy is missing. Works on a downscaled copy, so it is fast.
    """
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        return 0.0
    small = gray.copy()
    small.thumbnail((900, 900))
    best, best_score = 0.0, -1.0
    base_score = None
    a = -max_angle
    while a <= max_angle + 1e-9:
        r = small.rotate(a, resample=2, expand=False, fillcolor=255)
        arr = 255 - np.asarray(r, dtype=np.float32)
        rows = arr.sum(axis=1)
        score = float(np.var(np.diff(rows)))
        if abs(a) < 1e-9:
            base_score = score
        if score > best_score:
            best, best_score = a, score
        a += step
    # only rotate when it clearly helps (sparse pages give noisy scores)
    if base_score is not None and best_score < base_score * 1.15:
        return 0.0
    return round(best, 2)


def ocr_image(img, scale: float, engine: str = "tesseract") -> list[Word]:
    """OCR an image; coordinates are divided by ``scale`` to match PDF points."""
    w0 = img.width
    img = _preprocess(img)
    scale = scale * img.width / w0  # account for deskew padding/upscaling
    if engine == "rapidocr":
        return _ocr_rapid(img, scale)
    return _ocr_tesseract(img, scale)


def _windows_tesseract_dirs() -> list[Path]:
    dirs = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            dirs += [Path(base) / "Tesseract-OCR", Path(base) / "Programs" / "Tesseract-OCR"]
    return dirs


def _configure_tesseract(pytesseract) -> None:
    """On Windows the installer doesn't put Tesseract on PATH, and installing extra languages in
    Program Files needs admin: look in the usual places so the app works however it is started."""
    if os.name != "nt":
        return
    if pytesseract.pytesseract.tesseract_cmd == "tesseract" and not shutil.which("tesseract"):
        for d in _windows_tesseract_dirs():
            if (d / "tesseract.exe").is_file():
                pytesseract.pytesseract.tesseract_cmd = str(d / "tesseract.exe")
                break
    # Tesseract handles paths in the ANSI code page: data or temp files under a user folder like
    # C:\Users\Álvaro can fail to open. Always hand it an ASCII folder that has 'por'.
    tessdata = windows_tessdata_dir(pytesseract.pytesseract.tesseract_cmd)
    if tessdata:
        os.environ["TESSDATA_PREFIX"] = tessdata
    tmp = tempfile.gettempdir()
    if not tmp.isascii():
        tmp = short_path(tmp)
        if not tmp.isascii():
            tmp = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "pdf-ofx", "tmp")
            os.makedirs(tmp, exist_ok=True)
        tempfile.tempdir = tmp  # pytesseract writes its input image and output here


WINDOWS_TESSDATA = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "pdf-ofx", "tessdata")


def windows_tessdata_dir(tesseract_cmd: str = "tesseract") -> str | None:
    """First tessdata folder with Portuguese data whose path is ASCII (or has an ASCII 8.3 name).

    Looks at TESSDATA_PREFIX, %ProgramData%\\pdf-ofx\\tessdata (no admin needed, no accents),
    the folder next to tesseract.exe, then the usual install folders."""
    exe = shutil.which(tesseract_cmd)
    cands = [os.environ.get("TESSDATA_PREFIX"), WINDOWS_TESSDATA, str(Path(exe).parent / "tessdata") if exe else None]
    cands += [str(d / "tessdata") for d in _windows_tesseract_dirs()]
    for c in cands:
        if not c or not os.path.isfile(os.path.join(c, "por.traineddata")):
            continue
        p = c if c.isascii() else short_path(c)
        if p.isascii():
            return p
    return None


def short_path(path: str) -> str:
    """Windows 8.3 short form of an existing path (ASCII even for accented folder names);
    the path unchanged elsewhere or when short names are disabled."""
    if os.name != "nt":
        return path
    import ctypes

    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
    return buf.value if 0 < n < len(buf) else path


def _ocr_tesseract(img, scale: float) -> list[Word]:
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("OCR needs pytesseract and the Tesseract binary with 'por' data "
                           "(pip install pytesseract; apt/brew install tesseract tesseract-lang)") from exc
    _configure_tesseract(pytesseract)
    try:
        pytesseract.get_tesseract_version()
    except Exception as exc:
        raise RuntimeError("Tesseract (OCR) não encontrado. Ele é necessário para PDFs escaneados e fotos: "
                           "instale-o (no Windows: winget install UB-Mannheim.TesseractOCR) "
                           "com o idioma português") from exc
    langs = "por"
    try:
        if "por" not in pytesseract.get_languages(config=""):
            log.warning("Tesseract 'por' language data not found; using 'eng'")
            langs = "eng"
    except Exception:  # pragma: no cover
        pass
    try:
        data = pytesseract.image_to_data(img, lang=langs, config="--psm 6 -c preserve_interword_spaces=1",
                                         output_type=pytesseract.Output.DICT)
    except UnicodeDecodeError as exc:  # Tesseract's own error message, in the ANSI code page
        raise RuntimeError("o Tesseract não conseguiu abrir os dados do idioma "
                           f"('{langs}') em {os.environ.get('TESSDATA_PREFIX') or 'tessdata'}: "
                           "confira se o arquivo por.traineddata está nessa pasta") from exc
    _reread_dates(img, data, pytesseract)
    return words_from_tesseract(data, scale)


_OCR_NOISE = ("|", "||", "¦", "!", "_", "—")


def words_from_tesseract(data: dict, scale: float) -> list[Word]:
    """Words from a Tesseract ``image_to_data`` dict (pytesseract or the browser's tesseract.js)."""
    words = []
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        if not text or text in _OCR_NOISE:
            continue
        if text == "€" and words and _AMOUNT_TOKEN.search(words[-1].text):
            text = "C"  # the credit marker after a balance ("44.779,86 C") read as a euro sign
        try:
            if float(data["conf"][i]) < 0:
                continue
        except (TypeError, ValueError):
            pass
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(Word(normalize(fix_ocr_token(text)), x / scale, (x + w) / scale, y / scale, (y + h) / scale))
    return words


_AMOUNT_TOKEN = re.compile(r"\d,\d{2}[-+CD*]?$")
_DATE_TOKEN = re.compile(r"\d{1,2}/\d{1,2}")
_SUSPECT_DATE = re.compile(r"^(?=(?:\D*\d){2})[0-9OolISBhH.\-]{3,7}$")
_READ_DATE = re.compile(r"^(?:\d{1,4}\s?)?\d{1,2}/\d{1,2}(?:/\d{2,4})?$")


def reread_candidates(data: dict, img_w: int, img_h: int) -> list[list[tuple[int, tuple]]]:
    """Tesseract sometimes drops the slash of a short date next to another number ("2 15/10" read
    as "2 150"). On a line that has an amount but no date, the first numeric tokens are re-read alone
    with a digits-and-slash whitelist. Returns, per suspect line, ``(token index, crop box)`` in order."""
    lines: dict[tuple, list[int]] = {}
    for i, text in enumerate(data["text"]):
        if (text or "").strip():
            lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(i)
    out = []
    for idx in lines.values():
        texts = [data["text"][i].strip() for i in idx]
        if not any(_AMOUNT_TOKEN.search(t) for t in texts) or any(_DATE_TOKEN.search(t) for t in texts[:2]):
            continue
        cands = []
        for pos, i in enumerate(idx[:3]):
            if not _SUSPECT_DATE.match(texts[pos]) or _AMOUNT_TOKEN.search(texts[pos]):
                continue
            h = data["height"][i]
            left = data["left"][idx[pos - 1]] + data["width"][idx[pos - 1]] + 2 if pos else data["left"][i] - h
            right = data["left"][idx[pos + 1]] - 2 if pos + 1 < len(idx) else data["left"][i] + data["width"][i] + h
            box = (max(left, 0), max(data["top"][i] - h // 3, 0), min(right, img_w),
                   min(data["top"][i] + h + h // 3, img_h))
            if box[2] - box[0] < 4:
                continue
            cands.append((i, box))
        if cands:
            out.append(cands)
    return out


def apply_reread(data: dict, i: int, got: str) -> bool:
    """Keep a re-read token only if it is a date. Edits ``data``; returns True when used."""
    got = re.sub(r"\s+", "", got or "")
    if _READ_DATE.match(got):
        log.debug("OCR date re-read: %r -> %r", data["text"][i], got)
        data["text"][i] = got
        return True
    return False


def _reread_dates(img, data, pytesseract) -> None:
    for cands in reread_candidates(data, img.width, img.height):
        for i, box in cands:
            try:
                got = pytesseract.image_to_string(
                    img.crop(box), config="--psm 7 -c tessedit_char_whitelist=0123456789/").strip()
            except Exception:  # pragma: no cover
                continue
            if apply_reread(data, i, got):
                break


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

    # a minus sign read as a quote/tilde glued to an amount: “187,43 -> -187,43
    tok = re.sub(r"^[“”\"'~=—–_](?=(?:R\$)?\d[\d.]*,\d{2}\b)", "-", tok)
    # an asterisk read as a quote after an amount (Sicoob blocked deposits): 6.254,00" -> 6.254,00*
    tok = re.sub(r"(\d,\d{2})[\"”“]$", r"\1*", tok)
    # the "*" of card descriptors read as an opening quote: UBER “TRIP -> UBER *TRIP
    tok = re.sub(r"^[“\"](?=[A-Z]{2,}$)", "*", tok)

    core = tok.strip("R$()+-*")
    if len(core) >= 3 and re.fullmatch(r"[\dOolI|SB.,/]+", core) and re.search(r"\d", core) \
            and re.search(r"[.,/]", core):
        return tok.replace(core, core.translate(_OCR_DIGIT_FIX))
    return tok


# ---------------------------------------------------------------- lines

def group_lines(words: list[Word], page: int = 0, tol: float | None = None) -> list[Line]:
    """Cluster words into visual lines by vertical position, then sort left to right."""
    if not words:
        return []
    if tol is None:
        hs = sorted(w.bottom - w.top for w in words)
        tol = max(3.0, 0.45 * hs[len(hs) // 2])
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
                    ln.ocr = p.source == "ocr"
                    out.append(ln)
        else:
            for ln in group_lines(p.words, p.number):
                ln.block = p.number * 2
                ln.ocr = p.source == "ocr"
                out.append(ln)
    return out
