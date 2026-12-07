"""Browser version: the same conversion code, run by Pyodide inside the user's browser.

The page (``site/app.js``) reads the file locally, calls these functions with JSON strings, and does
the parts Python cannot do there: rendering scanned pages (pdf.js) and OCR (tesseract.js). Nothing
is sent to a server. The flow for one file is:

1. ``open_file`` reads the text layer and returns the pages that need OCR;
2. for each of them the page runs Tesseract and calls ``reread_boxes`` / ``set_ocr_page``;
3. ``convert`` builds the statement; ``review``, ``ofx`` and ``zip`` work like the local server.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from .convert import Options, convert_document
from .extract import (IMAGE_SUFFIXES, MIN_CHARS_FOR_TEXT_PAGE, PasswordRequired, _is_password_error,
                      apply_reread, reread_candidates, words_from_tesseract)
from .models import Document, Page, Word
from .parsers.banks import BANKS
from .review import ReviewError, apply_review
from .textutil import normalize
from .web import Item, Store, build_ofx, ofx_name, payload

# browsers cannot decode TIFF, so the web version takes the other formats
WEB_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}

store = Store()


def _ok(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _err(msg: str, **extra) -> str:
    return json.dumps({"error": msg, **extra}, ensure_ascii=False)


def banks() -> str:
    return _ok([{"key": b.key, "code": b.code, "name": b.name} for b in BANKS])


def open_file(key: str, filename: str, path: str, password: str | None = None, ocr: str = "auto") -> str:
    """Read the file at ``path`` (in Pyodide's memory file system). Returns JSON with
    ``ocr_pages`` (pages the browser must OCR), or ``error`` / ``password_required``."""
    filename = Path((filename or "arquivo.pdf").replace("\\", "/")).name or "arquivo.pdf"
    suffix = Path(filename).suffix.lower()
    item = store.items.get(key)
    if item is None:
        item = Item(filename=filename, data=Path(path).read_bytes())
        with store.lock:
            store.items[key] = item
    if suffix not in WEB_SUFFIXES:
        if suffix in IMAGE_SUFFIXES:
            return _err(f"o navegador não abre imagens {suffix}: salve como JPG ou PNG")
        return _err(f"tipo de arquivo não suportado: {suffix or '(sem extensão)'}")
    item.statement = None
    if suffix in IMAGE_SUFFIXES:
        item.extra = {"pages": [Page(0, 0, 0, [], "ocr")], "pending": {0}}
        return _ok({"ocr_pages": [{"page": 0, "image": True}]})
    try:
        pages = _text_pages(item.data, password, ocr)
    except PasswordRequired:
        return _err("senha incorreta" if password else "PDF protegido por senha", password_required=True)
    except Exception as exc:  # pragma: no cover - malformed PDFs
        return _err(f"não foi possível ler o PDF: {exc}")
    item.password = password
    pending = [p for p in pages if p.source == "ocr"]
    item.extra = {"pages": pages, "pending": {p.number for p in pending}}
    return _ok({"ocr_pages": [{"page": p.number, "width": p.width, "height": p.height} for p in pending],
                "page_count": len(pages)})


def _text_pages(data: bytes, password, ocr: str) -> list[Page]:
    import pdfplumber

    try:
        pdf = pdfplumber.open(io.BytesIO(data), password=password or "")
    except Exception as exc:
        if _is_password_error(exc):
            raise PasswordRequired("pdf") from exc
        raise
    pages: list[Page] = []
    with pdf:
        try:
            for i, p in enumerate(pdf.pages):
                n_chars = len(p.chars)
                if ocr == "force" or (ocr == "auto" and n_chars < MIN_CHARS_FOR_TEXT_PAGE):
                    pages.append(Page(i, float(p.width), float(p.height), [], "ocr"))
                    continue
                raw = p.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False,
                                      use_text_flow=False)
                words = [Word(normalize(w["text"]), w["x0"], w["x1"], w["top"], w["bottom"]) for w in raw]
                pages.append(Page(i, float(p.width), float(p.height), words, "text"))
        except Exception as exc:
            if _is_password_error(exc):
                raise PasswordRequired("pdf") from exc
            raise
    return pages


def reread_boxes(data_json: str, img_w: int, img_h: int) -> str:
    """Crop boxes the browser should re-read with a digits-and-slash whitelist (see extract.py)."""
    data = json.loads(data_json)
    return _ok([[[i, list(box)] for i, box in cands] for cands in reread_candidates(data, img_w, img_h)])


def set_ocr_page(key: str, page: int, data_json: str, rereads_json: str, scale: float,
                 width_pt: float, height_pt: float) -> str:
    """Store the OCR result of one page. ``data_json`` is Tesseract's image_to_data as a dict of
    lists; ``rereads_json`` is, per suspect line, ``[[token index, text read], ...]`` in order;
    ``scale`` is image pixels per PDF point."""
    item = store.get(key)
    data = json.loads(data_json)
    for cands in json.loads(rereads_json or "[]"):
        for i, got in cands:
            if apply_reread(data, int(i), got):
                break
    pages: list[Page] = item.extra["pages"]
    pg = pages[page]
    pg.words = words_from_tesseract(data, float(scale))
    if not pg.width:
        pg.width, pg.height = float(width_pt), float(height_pt)
    item.extra["pending"].discard(page)
    return _ok({"words": len(pg.words)})


def convert(key: str, options_json: str = "{}") -> str:
    try:
        item = store.get(key)
        if item.extra.get("pending"):
            raise ValueError("OCR ainda não terminou")
        opts = json.loads(options_json or "{}")
        doc = Document(item.filename, item.extra["pages"])
        st = convert_document(doc, Options(bank=opts.get("bank") or None, kind=opts.get("kind") or None,
                                           exclude_sweeps=bool(opts.get("exclude_sweeps"))))
        item.statement = st
        result = payload(st, item)
        result["id"] = key
        return _ok(result)
    except (ReviewError, ValueError, LookupError) as exc:
        return _err(str(exc))


def review(req_json: str) -> str:
    try:
        req = json.loads(req_json)
        item = store.get(req.get("id", ""))
        if item.statement is None:
            raise ValueError("arquivo ainda não convertido")
        st = apply_review(item.statement, req)
        result = payload(st, item)
        result["id"] = req["id"]
        return _ok(result)
    except (ReviewError, ValueError, LookupError) as exc:
        return _err(str(exc))


def ofx(req_json: str):
    """Returns ``(filename, bytes)`` or raises ValueError with a message for the user."""
    req = json.loads(req_json)
    item = store.get(req.get("id", ""))
    _, data = build_ofx(item, req)
    return ofx_name(item.filename), data


def zip_all(req_json: str) -> bytes:
    req = json.loads(req_json)
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in req.get("items") or []:
            item = store.get(entry.get("id", ""))
            _, data = build_ofx(item, entry)
            name = ofx_name(item.filename)
            base, n = name[:-4], 2
            while name in used:
                name, n = f"{base} ({n}).ofx", n + 1
            used.add(name)
            zf.writestr(name, data)
    if not used:
        raise ValueError("nenhum arquivo pronto para baixar")
    return buf.getvalue()


def forget(key: str) -> None:
    with store.lock:
        store.items.pop(key, None)
