"""Uploads are written to a temp folder that must always be deleted, even when conversion fails.

On Windows an open file can't be deleted: a PDF left open after an OCR error made the temp cleanup
fail with WinError 32, which hid the real error and broke every later upload.
"""
import glob
import os
import tempfile
import threading
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image, ImageDraw

from pdf_ofx import __version__, extract
from pdf_ofx.extract import load_document
from pdf_ofx.web import Item, Store, convert_item, make_handler, remove_tree, running_instance


def _scanned_pdf(path):
    img = Image.new("RGB", (1240, 1754), "white")
    ImageDraw.Draw(img).text((100, 100), "EXTRATO 01/01/2026 PIX 10,00", fill="black")
    img.save(path, "PDF", resolution=150)
    return path


def _temp_dirs():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "pdf-ofx-*")))


def _boom(*a, **k):
    raise RuntimeError("OCR indisponível")


@pytest.mark.parametrize("loader", ["pdfplumber", "pdfium"])
def test_ocr_error_leaves_no_open_file(tmp_path, monkeypatch, loader):
    pdf = _scanned_pdf(tmp_path / "scan.pdf")
    monkeypatch.setattr(extract, "ocr_image", _boom)
    if loader == "pdfium":
        monkeypatch.setattr(extract, "_load_with_pdfplumber", _boom)
    with pytest.raises(RuntimeError, match="OCR"):
        load_document(pdf)
    os.remove(pdf)  # PermissionError on Windows if a handle leaked


def test_image_file_is_closed(tmp_path, monkeypatch):
    png = tmp_path / "foto.png"
    Image.new("RGB", (200, 100), "white").save(png, dpi=(300, 300))
    monkeypatch.setattr(extract, "ocr_image", lambda img, scale, engine: [])
    doc = load_document(png)
    assert doc.pages[0].width == pytest.approx(200 * 72 / 300, rel=1e-3)
    os.remove(png)


def test_failed_upload_reports_real_error_and_cleans_up(tmp_path, monkeypatch):
    data = _scanned_pdf(tmp_path / "scan.pdf").read_bytes()
    monkeypatch.setattr(extract, "ocr_image", _boom)
    before = _temp_dirs()
    item = Item(filename="extrato.pdf", data=data)
    for _ in range(2):  # the same file again must give the same (real) error
        with pytest.raises(RuntimeError, match="OCR indisponível"):
            convert_item(item, {})
    assert _temp_dirs() == before


@pytest.mark.skipif(os.name != "nt", reason="Windows code-page behaviour")
def test_accented_tessdata_path_is_made_ascii(tmp_path, monkeypatch):
    import pytesseract

    d = tmp_path / "Álvaro" / "tessdata"
    d.mkdir(parents=True)
    (d / "por.traineddata").write_bytes(b"")
    monkeypatch.setenv("TESSDATA_PREFIX", str(d))
    monkeypatch.setattr(extract, "WINDOWS_TESSDATA", str(tmp_path / "nada"))
    monkeypatch.setattr(extract, "_windows_tesseract_dirs", lambda: [])
    monkeypatch.setattr(pytesseract.pytesseract, "tesseract_cmd", "nao-existe.exe")
    extract._configure_tesseract(pytesseract)
    prefix = os.environ["TESSDATA_PREFIX"]
    if extract.short_path(str(d)) == str(d):
        pytest.skip("8.3 short names disabled on this volume")
    assert prefix.isascii() and os.path.samefile(prefix, d)


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_missing_tessdata_prefix_falls_back_to_ascii_folder(tmp_path, monkeypatch):
    # e.g. a folder only an app-container (MSIX) process could see: skip it, use the shared one
    good = tmp_path / "tessdata"
    good.mkdir()
    (good / "por.traineddata").write_bytes(b"")
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path / "Álvaro" / "nao-existe"))
    monkeypatch.setattr(extract, "WINDOWS_TESSDATA", str(good))
    assert extract.windows_tessdata_dir("nao-existe.exe") == extract.short_path(str(good))


def test_tesseract_message_decode_error_becomes_readable(monkeypatch):
    import pytesseract

    def bad(*a, **k):
        raise UnicodeDecodeError("utf-8", b"Error opening data file C:\\Users\\\xc1lvaro", 33, 34, "invalid start byte")

    monkeypatch.setattr(pytesseract, "image_to_data", bad)
    monkeypatch.setattr(pytesseract, "get_tesseract_version", lambda: "5")
    monkeypatch.setattr(pytesseract, "get_languages", lambda config="": ["por"])
    with pytest.raises(RuntimeError, match="Tesseract não conseguiu abrir os dados do idioma"):
        extract._ocr_tesseract(Image.new("L", (10, 10), 255), 1.0)


def test_remove_tree_never_raises(tmp_path, monkeypatch):
    d = tmp_path / "x"
    d.mkdir()
    (d / "f").write_text("a")

    def locked(*a, **k):
        raise PermissionError(32, "in use")

    monkeypatch.setattr("pdf_ofx.web.shutil.rmtree", locked)
    assert remove_tree(d, attempts=2, delay=0) is False
    monkeypatch.undo()
    assert remove_tree(d) is True and not d.exists()
    assert remove_tree(d) is True  # already gone


def test_running_instance_detects_same_version():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Store(), "t", set()))
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(Store(), "t", {f"127.0.0.1:{port}"})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert running_instance("127.0.0.1", port) == f"http://127.0.0.1:{port}/"
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert running_instance("127.0.0.1", port, timeout=0.3) is None
    assert __version__
